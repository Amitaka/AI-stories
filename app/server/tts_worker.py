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
# Model output can exceed full scale; the 16-bit WAV it is encoded from would hard-clip it into crackles.
PEAK_LIMIT = 0.95
# Idle VRAM the allocator may keep between lines before it is handed back to the driver.
IDLE_VRAM_LIMIT = 2 * 2**30


def spoken_request(text: str) -> tuple[str, dict]:
    """Japanese line -> (text sent to Irodori, extra sampling arguments)."""
    if not EXCLAIM_RUN.search(text):
        return text, {}
    single = EXCLAIM_RUN.sub(lambda m: '！？' if re.search('[？?]', m.group()) else '！', text)
    return single, {'speaker_kv_scale': EXCLAIM_SPEAKER_KV_SCALE}


def limit_peak(audio):
    """Scale a waveform down so its peak stays at PEAK_LIMIT (works on tensors and arrays)."""
    peak = float(abs(audio).max())
    return audio * (PEAK_LIMIT / peak) if peak > PEAK_LIMIT else audio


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
            with redirect_stdout(sys.stderr):
                result = tts.synthesize(SamplingRequest(
                    text=text, caption=caption,
                    ref_wavs=[str(p) for p in job_references],
                    num_steps=options['tts_steps'], duration_scale=options['duration_scale'], **extra,
                ), log_fn=lambda message: print(message, file=sys.stderr))
                save_wav(tmp, limit_peak(result.audio), result.sample_rate)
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
