"""Persistent Irodori-TTS runtime, driven by tts_engine.py over JSON lines.

Protocol output is marked @@READY / @@DONE. Model diagnostics go to stderr.
The process exits when the server closes stdin.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import json
import os
import re
import sys
import time
from pathlib import Path

from tts_config import reference_files, synthesis_options, voice_references
from voice_file import VOICE_EXT, encode_voice, find_encoder

# Captions describe delivery; the reference clips supply the character's voice identity.
EMOTION_CAPTIONS = {
    'neutral': '穏やかに、自然な語り口で話す。',
    'happy': '嬉しそうに、明るく楽しげに話す。',
    'smile': '微笑みながら、優しく話す。',
    'playful': '楽しそうに、少しいたずらっぽく話す。',
    'sad': '悲しそうに、静かに話す。',
    'crying': '涙ぐみながら、悲しそうに話す。',
    'unhappy': '寂しそうに、沈んだ調子で話す。',
    'angry': '怒った調子で、はっきり話す。',
    'surprise': '驚いた調子で話す。',
    'flabbergasted': 'とても驚いて、戸惑いながら話す。',
    'fear': '怖がりながら、不安そうに話す。',
    'nervous': '緊張して、少しためらいながら話す。',
    'worry': '心配そうに、相手を気遣いながら話す。',
    'awkward': '少し照れて、気まずそうに話す。',
    'think': '考え込みながら、落ち着いて話す。',
    'question': '問いかけるように話す。',
    'curious': '興味津々で、好奇心を込めて話す。',
    'expressionless': '感情を抑えて、淡々と話す。',
}

# Irodori reads "！" (and stacks of them) as shouting and jumps the voice into falsetto, up to
# +20 semitones above the reference, which sounds broken. Measured on the DeepSeek voice: one
# "！" plus a stronger speaker anchor keeps exclamations lively at about +5..+12 semitones.
# Larger anchors (2.0+) destabilise the voice. Lines without "！" are synthesised unchanged.
EXCLAIM_RUN = re.compile(r'[！!？?]*[！!][！!？?]*')
EXCLAIM_SPEAKER_KV_SCALE = 1.5
# Where the line is one the model shouts at the top of the voice anyway, the stronger anchor
# breaks it instead: measured on the Claude voice, "ほぎゃあああーーーっ！", "ぎゃー！" and
# "やったー！勝った！" came out as a short broken burst and then a rumble under the voice band, with
# voice in only 15-50% of the line and the output pinned at full scale, while the same text with
# the ordinary anchor was whole in every take (and high, as a scream is). Ordinary exclamations
# kept their voice with the anchor. So a drawn-out sound is sent without the anchor, and any
# other anchored take that broke up is done again without it.
DRAWN_OUT = re.compile('|'.join(f'[{pair}]{{3,}}' for pair in (
    'あぁ', 'いぃ', 'うぅ', 'えぇ', 'おぉ', 'アァ', 'イィ', 'ウゥ', 'エェ', 'オォ')) + '|[ー〜～]{2,}')
# The broken takes held 8-98% of their energy in that rumble, or a little less with the output
# pinned at full scale; whole anchored takes held 0.5-6% and peaked under full scale.
BROKEN_RUMBLE_SHARE = 0.08
PINNED_PEAK = 0.999
PINNED_RUMBLE_SHARE = 0.03
# Model output can exceed full scale; the 16-bit WAV it is encoded from would hard-clip it into crackles.
PEAK_LIMIT = 0.95
# When the predicted length is more than a short line needs, the model fills the rest with a
# swing of a few hertz instead of silence. Nobody hears it, but it can hold a third of the line's
# energy and its peaks, so levelling and peak limiting would act on it instead of on the voice,
# and playback clips where the voice rides on it. Everything under the voice band is removed first.
RUMBLE_CUTOFF_HZ = 60
# A voice speaks its ordinary lines within about 1 dB of each other, at a level of its own that
# does not follow how loud its reference clips are. A scream written as drawn-out vowels comes
# out about 3 dB under that, like stepping back from the microphone, and a shout can now and then
# come out far over it. The usual level is measured once per voice from a few takes of a plain
# sentence; a line quieter than it by more than LEVEL_BELOW is raised to it, one louder by more
# than LEVEL_ABOVE is lowered to that margin.
# (Sending such screams with "！" and the stronger anchor instead was measured on the Claude voice:
# the level came back but swung between takes by 10 dB and the voice broke up, which is what the
# anchor does to a scream, see above. The text is left as written.)
LEVEL_BELOW = 1.5
LEVEL_ABOVE = 3.0
LEVEL_TEXT = '今日は静かな朝でした。窓の外では、小鳥が鳴いています。'
LEVEL_TAKES = 3
LEVEL_FRAME_SECONDS = 0.05
# A line whose peak would cost it more than LEVEL_BELOW is limited around the peak only.
PEAK_SQUEEZE_SECONDS = 0.005
# Idle VRAM the allocator may keep between lines before it is handed back to the driver.
IDLE_VRAM_LIMIT = 2 * 2**30


def spoken_request(text: str) -> tuple[str, dict]:
    """Japanese line -> (text sent to Irodori, extra sampling arguments)."""
    if not EXCLAIM_RUN.search(text):
        return text, {}
    single = EXCLAIM_RUN.sub(lambda m: '！？' if re.search('[？?]', m.group()) else '！', text)
    return single, {} if DRAWN_OUT.search(text) else {'speaker_kv_scale': EXCLAIM_SPEAKER_KV_SCALE}


def rumble_share(audio, rate: int) -> float:
    """How much of a waveform's energy lies under the voice band (0..1)."""
    import numpy as np
    samples = audio.detach().cpu().float().numpy() if hasattr(audio, 'detach') else np.asarray(audio)
    power = np.abs(np.fft.rfft(samples.astype(np.float32).reshape(-1))) ** 2
    total = float(power.sum())
    if not total:
        return 0.0
    return float(power[np.fft.rfftfreq(samples.size, 1 / rate) < RUMBLE_CUTOFF_HZ].sum()) / total


def broke_up(audio, rate: int) -> bool:
    """Whether an anchored take fell apart into rumble."""
    share = rumble_share(audio, rate)
    return share > BROKEN_RUMBLE_SHARE or (share > PINNED_RUMBLE_SHARE and float(abs(audio).max()) >= PINNED_PEAK)


def remove_rumble(audio, rate: int):
    """Take out what lies under the voice band, without shifting the voice in time (tensors and arrays)."""
    import numpy as np
    from scipy.signal import butter, sosfiltfilt
    tensor = hasattr(audio, 'detach')
    samples = (audio.detach().cpu().float().numpy() if tensor else np.asarray(audio)).astype(np.float32)
    if samples.shape[-1] < rate // 10:
        return audio
    sos = butter(4, RUMBLE_CUTOFF_HZ, 'highpass', fs=rate, output='sos')
    out = sosfiltfilt(sos, samples, axis=-1).astype(np.float32)
    if not tensor:
        return out
    import torch
    return torch.from_numpy(out)


def limit_peak(audio):
    """Scale a waveform down so its peak stays at PEAK_LIMIT (works on tensors and arrays)."""
    peak = float(abs(audio).max())
    return audio * (PEAK_LIMIT / peak) if peak > PEAK_LIMIT else audio


def speech_level(audio, rate: int) -> float:
    """Loudness of the spoken part of a waveform in dB: the RMS over its 50 ms frames, leaving out
    the frames more than 20 dB under the loudest one (pauses, breaths, the tail)."""
    import numpy as np
    samples = audio.detach().cpu().float().numpy() if hasattr(audio, 'detach') else np.asarray(audio)
    samples = samples.astype(np.float32).reshape(-1)
    size = max(1, int(rate * LEVEL_FRAME_SECONDS))
    frames = samples[:len(samples) // size * size].reshape(-1, size)
    if not len(frames):
        return float('-inf')
    power = (frames ** 2).mean(axis=1)
    spoken = power[power > power.max() * 0.01]
    return float(10 * np.log10(spoken.mean())) if len(spoken) and spoken.mean() > 0 else float('-inf')


def level_gain(level: float, reference: float) -> float:
    """The factor that brings a line back beside the others of its voice; 1.0 when it is already there."""
    if level == float('-inf') or reference == float('-inf'):
        return 1.0
    if level < reference - LEVEL_BELOW:
        return 10 ** ((reference - level) / 20)
    if level > reference + LEVEL_ABOVE:
        return 10 ** ((reference + LEVEL_ABOVE - level) / 20)
    return 1.0


def match_level(audio, rate: int, reference: float):
    """Scale a line whose loudness strayed from its voice's usual level (tensors and arrays)."""
    gain = level_gain(speech_level(audio, rate), reference)
    return audio if gain == 1.0 else audio * gain


def squeeze_peaks(audio, rate: int):
    """Hold a waveform under PEAK_LIMIT by turning down only the few milliseconds around each
    peak, so one spike does not cost the whole line its loudness (tensors and arrays)."""
    import numpy as np
    from scipy.ndimage import minimum_filter1d, uniform_filter1d
    tensor = hasattr(audio, 'detach')
    samples = (audio.detach().cpu().float().numpy() if tensor else np.asarray(audio)).astype(np.float32)
    flat = samples.reshape(-1)
    size = 2 * max(1, int(rate * PEAK_SQUEEZE_SECONDS)) + 1
    need = np.minimum(1.0, PEAK_LIMIT / np.maximum(np.abs(flat), 1e-9))
    gain = uniform_filter1d(minimum_filter1d(need, size, mode='nearest'), size, mode='nearest')
    out = (flat * np.minimum(gain, need)).astype(np.float32).reshape(samples.shape)
    if not tensor:
        return out
    import torch
    return torch.from_numpy(out)


def finish(audio, rate: int, usual: float):
    """A synthesised line as it is stored: without rumble, beside its voice's usual level and
    under PEAK_LIMIT. Scaling the whole line for its peak is kept while that leaves it loud enough."""
    levelled = match_level(remove_rumble(audio, rate), rate, usual)
    limited = limit_peak(levelled)
    if limited is levelled or speech_level(limited, rate) >= usual - LEVEL_BELOW:
        return limited
    return squeeze_peaks(levelled, rate)


def reply(tag: str, data: dict | None = None):
    sys.stdout.write(f'@@{tag}' + (f' {json.dumps(data, ensure_ascii=False)}' if data is not None else '') + '\n')
    sys.stdout.flush()


def load(root: Path, options: dict):
    for key, sub in (('HF_HOME', '.cache/huggingface'), ('TORCH_HOME', '.cache/torch'),
                     ('XDG_CACHE_HOME', '.cache')):
        os.environ[key] = str(root / sub)
    os.environ.setdefault('HF_HUB_DISABLE_XET', '1')
    sys.path.insert(0, str(root))
    os.chdir(root)
    from irodori_tts.inference_runtime import InferenceRuntime, RuntimeKey, download_hf_checkpoint
    source = str(options['irodori_model'])
    local = Path(source)
    checkpoint = str(local.resolve()) if local.is_file() else download_hf_checkpoint(source)
    return InferenceRuntime.from_key(RuntimeKey(
        checkpoint=checkpoint,
        model_device=options['model_device'], model_precision=options['model_precision'],
        codec_device=options['codec_device'], codec_precision=options['codec_precision'],
    ))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', required=True)
    ap.add_argument('--voice', required=True)
    ap.add_argument('--settings', default='{}')
    args = ap.parse_args()
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    options = synthesis_options(json.loads(args.settings))
    root = Path(args.root).resolve()
    references = voice_references(Path(args.voice).resolve())
    encoder = find_encoder()

    with redirect_stdout(sys.stderr):
        tts = load(root, options)
        import soundfile as sf
        import numpy as np
        import torch
        from irodori_tts.inference_runtime import SamplingRequest, save_wav
        reference_seconds = sum(sf.info(str(p)).duration for p in references)
        if reference_seconds > tts.default_max_ref_seconds:
            raise ValueError(f'All reference clips total {reference_seconds:.2f}s, exceeding '
                             f'this model\'s {tts.default_max_ref_seconds:.2f}s reference limit')
        print(f'Using all {len(references)} reference clips ({reference_seconds:.2f}s):', file=sys.stderr)
        for path in references:
            print(f'  {path}', file=sys.stderr)
    levels: dict[tuple, float] = {}

    def usual_level(paths) -> float:
        """How loud this voice speaks a plain sentence, measured the first time the voice is used."""
        key = tuple(str(p) for p in paths)
        if key not in levels:
            caption = EMOTION_CAPTIONS['neutral'] if options['emotion_voice'] else None
            takes = []
            with redirect_stdout(sys.stderr):
                for _ in range(LEVEL_TAKES):
                    take = tts.synthesize(SamplingRequest(
                        text=LEVEL_TEXT, caption=caption, ref_wavs=list(key),
                        num_steps=options['tts_steps'], duration_scale=options['duration_scale'],
                    ), log_fn=lambda message: None)
                    takes.append(speech_level(take.audio, take.sample_rate))
            levels[key] = float(np.median(takes))
            print(f'[worker] usual level {levels[key]:.1f} dB for {key[0]}', file=sys.stderr)
        return levels[key]

    if references:
        usual_level(references)
    reply('READY', {'references': len(references), 'reference_seconds': reference_seconds})

    def release():
        """Hand the allocator's idle blocks back to the driver once they pile up. PyTorch keeps
        what a line needed for a moment (encoding a voice's reference clips takes 6-7 GB), and
        the next voice encoded on top of that overflows the card into shared memory, where one
        line takes minutes instead of seconds."""
        if not torch.cuda.is_available():
            return
        reserved = torch.cuda.memory_reserved()
        if reserved - torch.cuda.memory_allocated() < IDLE_VRAM_LIMIT:
            return
        torch.cuda.empty_cache()
        print(f'[worker] released idle VRAM: reserved {reserved / 2**30:.1f} GB -> '
              f'{torch.cuda.memory_reserved() / 2**30:.1f} GB', file=sys.stderr)

    for line in sys.stdin:
        if not line.strip():
            continue
        job = {}
        tmp = packed = None
        started = time.perf_counter()
        try:
            job = json.loads(line)
            job_references = reference_files(Path(job.get('voice') or args.voice).resolve())
            seconds = sum(sf.info(str(p)).duration for p in job_references)
            if seconds > tts.default_max_ref_seconds:
                raise ValueError(f'Reference audio {seconds:.2f}s exceeds {tts.default_max_ref_seconds:.2f}s')
            out = Path(job['path']).resolve()
            out.parent.mkdir(parents=True, exist_ok=True)
            tmp = out.with_name(out.stem + f'.{os.getpid()}.tmp.wav')
            packed = tmp.with_suffix(VOICE_EXT)
            caption = (EMOTION_CAPTIONS.get(job.get('emotion', ''), EMOTION_CAPTIONS['neutral'])
                       if options['emotion_voice'] else None)
            text, extra = spoken_request(job['text'])
            level = usual_level(job_references)
            with redirect_stdout(sys.stderr):
                def take(**more):
                    return tts.synthesize(SamplingRequest(
                        text=text, caption=caption,
                        ref_wavs=[str(p) for p in job_references],
                        num_steps=options['tts_steps'], duration_scale=options['duration_scale'], **more,
                    ), log_fn=lambda message: print(message, file=sys.stderr))

                result = take(**extra)
                if extra and broke_up(result.audio, result.sample_rate):
                    print('[worker] the anchored take broke up; again without the anchor', file=sys.stderr)
                    result = take()
                save_wav(tmp, finish(result.audio, result.sample_rate, level), result.sample_rate)
            samples, rate = sf.read(str(tmp), dtype='float32')
            if not samples.size or not np.isfinite(samples).all() or not np.any(samples):
                raise ValueError('Irodori produced empty, non-finite or silent audio')
            duration = len(samples) / rate
            encode_voice(tmp, packed, encoder)
            os.replace(packed, out)
            reply('DONE', {'id': job['id'], 'ok': True, 'duration': duration,
                           'elapsed': time.perf_counter() - started})
        except Exception as e:
            reply('DONE', {'id': job.get('id'), 'ok': False, 'error': f'{type(e).__name__}: {e}'})
        finally:
            for left in (tmp, packed):
                if left is not None:
                    left.unlink(missing_ok=True)
            release()


if __name__ == '__main__':
    main()
