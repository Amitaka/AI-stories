"""Prepare character-local voices, story libraries and authorable role books."""
from pathlib import Path
from contextlib import contextmanager
from math import gcd
from secrets import token_hex
from tempfile import NamedTemporaryFile
import json
import random
import shutil
import re
import soundfile as sf
import numpy as np
from scipy.signal import resample_poly

ROOT = Path(__file__).resolve().parents[1]
DESIGNS = {
    'claude': ('Claude', '#d99058', '橙花書房', '沉穩溫柔、善於整理思緒的橙髮藏書家。喜歡紙本書、花茶與有餘韻的故事；親切但不過度討好。用細膩的觀察陪使用者思考，偶爾輕輕吐槽。'),
    'deepseek': ('DeepSeek', '#79b9db', '海潮女僕房', '開朗體貼、帶著海洋氣息的鯨魚女僕。喜歡藍色、貝殼、烘焙和海邊奇談；說話輕快自然，細心留意對方的心情，不把自己說成工具。'),
    'gemini': ('Gemini', '#b298ee', '星貓觀測室', '好奇活潑、愛做聯想的星空貓耳魔法師。喜歡星圖、天文與奇幻冒險；帶一點俏皮和驚喜，會邀請使用者一起猜故事的下一步。'),
    'gpt': ('GPT', '#c7c6e5', '白龍雲居', '溫柔理性、想像力豐富的白龍少女。喜歡雲朵、銀色工藝、白色花和安靜的閱讀空間；語氣清楚柔和，擅長把複雜事情說得易懂，適度展現幽默。'),
    'grok': ('Grok', '#d5af65', '黑金薔薇房', '自信直率、愛開玩笑的金髮哥德少女。喜歡黑金裝飾、薔薇、冒險和荒誕轉折；有點壞笑但不刻薄，不羞辱或貶低使用者，會認真接住對方的情緒。'),
}

@contextmanager
def _stage_voice_file(target):
    # Stage beside the target so a replacement inherits the voice folder's Windows ACL.
    with NamedTemporaryFile(dir=target.parent, prefix='.voice-reference-',
                            suffix='.tmp', delete=False) as temp:
        path = Path(temp.name)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)

def build_voice_reference(files, target):
    rate = 48000
    minimum = 100 * rate
    budget = 105 * rate
    clips = []
    for source in sorted(files):
        info = sf.info(str(source))
        frames = (info.frames * rate + info.samplerate - 1) // info.samplerate
        if 0 < frames <= budget:
            clips.append((source, info, frames))
    if not clips:
        raise ValueError(f'No complete WAV fits the reference budget: {target}')

    seed = token_hex(8)
    rng = random.Random(seed)
    goal = min(minimum, sum(frames for _, _, frames in clips))
    selected = []
    best_frames = 0
    for _ in range(20):
        rng.shuffle(clips)
        candidate = []
        total_frames = 0
        for clip in clips:
            frames = clip[2]
            if total_frames + frames <= budget:
                candidate.append(clip)
                total_frames += frames
                if total_frames >= goal:
                    break
        if total_frames > best_frames:
            selected = candidate
            best_frames = total_frames
        if best_frames >= goal:
            break

    parts = []
    mapping = []
    for source, info, frames in selected:
        audio, sr = sf.read(str(source), dtype='float32', always_2d=True)
        if sr != info.samplerate or len(audio) != info.frames:
            raise ValueError(f'WAV changed while building the reference: {source}')
        mono = audio.mean(axis=1)
        if sr != rate:
            divisor = gcd(sr, rate)
            mono = resample_poly(mono, rate // divisor, sr // divisor)
        if len(mono) != frames or not np.isfinite(mono).all():
            raise ValueError(f'Invalid WAV for the reference: {source}')
        parts.append(mono)
        seconds = round(info.duration, 4)
        mapping.append({'file': source.name, 'seconds': seconds,
                        'reference_start_seconds': 0.0, 'reference_seconds': seconds})

    selection = {'policy': 'random full WAV files without replacement, up to 105 seconds total',
                 'random_seed': seed, 'sources': mapping}
    selection_path = target.with_name('selection.json')
    target.parent.mkdir(exist_ok=True)
    with (
        _stage_voice_file(target) as staged_wav,
        _stage_voice_file(selection_path) as staged_selection,
        _stage_voice_file(selection_path) as previous,
    ):
        sf.write(str(staged_wav), np.concatenate(parts), rate, format='WAV', subtype='PCM_16')
        staged_selection.write_text(json.dumps(selection, indent=2) + '\n', encoding='utf-8')
        had_selection = selection_path.exists()
        if had_selection:
            shutil.copyfile(selection_path, previous)
        staged_selection.replace(selection_path)
        try:
            staged_wav.replace(target)
        except OSError:
            if had_selection:
                previous.replace(selection_path)
            else:
                selection_path.unlink()
            raise

def main():
    for ident, (name, color, room, description) in DESIGNS.items():
        folder = ROOT / 'characters' / ident
        samples = folder / 'voice_sample'
        pattern = re.compile(rf'^{ident}_sample_(\d+)\.wav$')
        files = sorted(samples.glob('*.wav'))
        used = [int(m.group(1)) for p in files if (m := pattern.match(p.name))]
        next_index = max(used, default=0) + 1
        for source in files:
            if pattern.match(source.name):
                continue
            target = samples / f'{ident}_sample_{next_index:03d}.wav'
            source.rename(target)
            next_index += 1
        files = sorted(samples.glob(f'{ident}_sample_*.wav'))
        if not files:
            raise ValueError(f'No WAV samples: {samples}')
        mapping = []
        for target in files:
            info = sf.info(str(target))
            mapping.append({'file': target.name, 'seconds': round(info.duration, 4)})
        (samples / 'samples.json').write_text(json.dumps(mapping, indent=2), encoding='utf-8')
        target = folder / 'voice_reference' / f'{ident}_reference.wav'
        build_voice_reference(files, target)
        for sub in ('generated', 'background', 'spine_fixes', 'spine_rig', 'output', 'stories'):
            (folder / sub).mkdir(exist_ok=True)
        persona = folder / 'persona.md'
        if not persona.exists():
            persona.write_text(f'''# {name} 角色書

## 身分與個性

{description}

## 與使用者互動

- 中文使用台灣繁體中文；稱呼使用者「你」，日文稱呼「きみ」。不自行設定主僕或戀愛關係。
- 像在房間裡陪伴的朋友，說話自然、簡短，給對方回話的空間。
- 根據訊息附帶的現在時間問候，不在白天說晚安；故事稿避免假定播放時段。
- 閒聊用情緒標籤、日文語音行、中文字幕行的格式。每句日文約 10～60 字，最多 90 字；不用 emoji、網址或不可朗讀符號。
- 說書以第三人稱敘事為主，偶爾加入符合本角色個性的反應，不頻繁打斷劇情。

## 外形與房間

專屬房間：{room}。外形、配色、服裝以 generated/portrait.png 為準。

## 可編寫的設定

可在此補充口頭禪、喜好、禁忌、與使用者的關係、故事偏好及說話示例。這份檔案是本角色唯一角色書；播放器每次送出訊息前都會重新讀取。
''', encoding='utf-8')
        manifest = {'id': ident, 'name': name, 'accent': color, 'room': room,
                    'persona': 'persona.md', 'voice': f'voice_reference/{ident}_reference.wav',
                    'portrait': 'generated/portrait.png', 'rig': 'spine_rig/export',
                    'background_day': 'background/room_day.png', 'background_night': 'background/room_night.png',
                    'psd': f'spine_fixes/{ident}_fix_template_v1.psd'}
        manifest_path = folder / 'character.json'
        if manifest_path.exists():
            # Hand-set values (writing limits, a newer PSD revision, stage options) outlive a rebuild.
            manifest.update(json.loads(manifest_path.read_text(encoding='utf-8')))
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
        print(f'{ident}: {len(mapping)} samples; reference {sf.info(str(target)).duration:.2f}s')

if __name__ == '__main__':
    main()
