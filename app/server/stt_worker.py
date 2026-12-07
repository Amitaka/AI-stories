"""Persistent Whisper runtime for the listener's microphone, driven by stt_engine.py over JSON lines.

Protocol output is marked @@READY / @@DONE. Model diagnostics go to stderr.
The process exits when the server closes stdin.
"""
from __future__ import annotations

import argparse
from contextlib import redirect_stdout
import json
import os
import sys
import time
from pathlib import Path

RATE = 16000
WINDOW = 30 * RATE  # Whisper hears 30 seconds at a time; longer recordings take the long-form path.
# Whisper invents a sentence ("謝謝觀看") for silence, so a recording this quiet is answered empty.
SILENCE_PEAK = 0.01
# Steers Chinese toward traditional characters and full-width punctuation; ja and auto need none.
PROMPTS = {'zh': '以下是繁體中文的句子。'}


def reply(tag: str, data: dict | None = None):
    sys.stdout.write(f'@@{tag}' + (f' {json.dumps(data, ensure_ascii=False)}' if data is not None else '') + '\n')
    sys.stdout.flush()


def mono_16k(samples, rate: int):
    """Any WAV the page sends -> float32 mono at 16 kHz."""
    import numpy as np
    if samples.ndim > 1:
        samples = samples.mean(axis=1)
    if rate != RATE:
        import librosa
        samples = librosa.resample(samples, orig_sr=rate, target_sr=RATE)
    return np.ascontiguousarray(samples, dtype='float32')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--root', required=True, help='Irodori-TTS folder; its .cache holds the model')
    ap.add_argument('--model', required=True)
    ap.add_argument('--device', default='cuda')
    args = ap.parse_args()
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8')
    root = Path(args.root).resolve()
    for key, sub in (('HF_HOME', '.cache/huggingface'), ('TORCH_HOME', '.cache/torch'),
                     ('XDG_CACHE_HOME', '.cache')):
        os.environ[key] = str(root / sub)
    os.environ.setdefault('HF_HUB_DISABLE_XET', '1')

    with redirect_stdout(sys.stderr):
        started = time.perf_counter()
        import numpy as np
        import soundfile as sf
        import torch
        from transformers import WhisperForConditionalGeneration, WhisperProcessor
        device = args.device if args.device != 'cuda' or torch.cuda.is_available() else 'cpu'
        dtype = torch.float16 if device == 'cuda' else torch.float32
        processor = WhisperProcessor.from_pretrained(args.model)
        model = WhisperForConditionalGeneration.from_pretrained(args.model, dtype=dtype).to(device).eval()
        prompts = {language: processor.get_prompt_ids(text, return_tensors='pt').to(device)
                   for language, text in PROMPTS.items()}
        loaded = started

    def transcribe(path: str, language: str) -> str:
        samples, rate = sf.read(path, dtype='float32', always_2d=False)
        samples = mono_16k(samples, rate)
        if not samples.size or float(np.abs(samples).max()) < SILENCE_PEAK:
            return ''
        long = len(samples) > WINDOW
        inputs = processor(samples, sampling_rate=RATE, return_tensors='pt', return_attention_mask=True,
                           **({'truncation': False, 'padding': 'longest'} if long else {}))
        options = {'task': 'transcribe'}
        if language in ('zh', 'ja'):
            options['language'] = language
        if language in prompts:
            options['prompt_ids'] = prompts[language]
        if long:
            options.update(return_timestamps=True, no_speech_threshold=0.6, logprob_threshold=-1.0,
                           compression_ratio_threshold=1.35, temperature=(0.0, 0.2, 0.4, 0.6, 0.8, 1.0))
        with torch.inference_mode():
            out = model.generate(inputs.input_features.to(device, dtype),
                                 attention_mask=inputs.attention_mask.to(device), **options)
        ids = out['sequences'] if isinstance(out, dict) else out
        text = processor.batch_decode(ids, skip_special_tokens=True)[0].strip()
        prompt = PROMPTS.get(language, '')
        return text[len(prompt):].strip() if prompt and text.startswith(prompt) else text

    # The first pass through a freshly loaded model takes about three seconds; spend them now,
    # while the listener is still speaking, instead of on their first sentence.
    try:
        with redirect_stdout(sys.stderr), torch.inference_mode():
            warm = processor(np.zeros(RATE, dtype='float32'), sampling_rate=RATE, return_tensors='pt')
            model.generate(warm.input_features.to(device, dtype), language='zh', task='transcribe', max_new_tokens=4)
    except Exception as e:
        print(f'[worker] warm-up pass skipped: {type(e).__name__}: {e}', file=sys.stderr)
    reply('READY', {'model': args.model, 'device': device, 'seconds': round(time.perf_counter() - loaded, 1)})

    for line in sys.stdin:
        if not line.strip():
            continue
        job = {}
        started = time.perf_counter()
        try:
            job = json.loads(line)
            with redirect_stdout(sys.stderr):
                text = transcribe(job['path'], job.get('language', 'zh'))
            reply('DONE', {'id': job['id'], 'ok': True, 'text': text,
                           'elapsed': round(time.perf_counter() - started, 2)})
        except Exception as e:
            reply('DONE', {'id': job.get('id'), 'ok': False, 'error': f'{type(e).__name__}: {e}'})


if __name__ == '__main__':
    main()
