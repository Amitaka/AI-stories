"""Turn chibi sprite sheets into the looping animations of the player's work window.

    tools/.venv/Scripts/python.exe tools/work_art.py <character|all> [name ...] [--changed] [--watch]
    tools/.venv/Scripts/python.exe tools/work_art.py <character|all> --transparent   # take in drawn sheets
    tools/.venv/Scripts/python.exe tools/work_art.py <character|all> --psd           # make work.psd to retouch

A character's animations (search, write, read, record) come from characters/<character>/image/work/:

- <name>.png, a sheet as drawn: a grid of equal cells read left to right, top to bottom, on a
  transparent (or still green #00FF00) background. Frames are pulled onto the first one.
- work.psd, made from the sheets by --psd for retouching: one group per animation, one layer (or
  group) per frame, all frames stacked on the same canvas. An animation that has a group in
  work.psd is built from it and its sheet is no longer read; layer visibility is ignored and the
  frames are used exactly where they are.

Writes characters/<character>/generated/work/<name>.webp, which the player serves at /work/<name>;
app/server/chat.py WORK_ART says which status line shows which one.
"""
from __future__ import annotations
import argparse
import re
import time
from pathlib import Path
import numpy as np
from PIL import Image
from psd_tools import PSDImage
from psd_tools.api.layers import Group, PixelLayer

ROOT = Path(__file__).resolve().parents[1]
SIZE = 352          # twice the window's 176 px
SATURATION = 0.78   # drawn sheets are more vivid than the portraits and rooms; --transparent tones them down
SHIFT = 40          # how far a drawn frame may sit off the first one and still be pulled back
ORDER = ['search', 'write', 'read', 'record']


def cut_out(cell: np.ndarray) -> np.ndarray:
    """Float RGBA with the green screen keyed out and its spill taken off the edges."""
    rgba = cell.astype(np.float32) / 255
    r, g, b, a = (rgba[..., i] for i in range(4))
    if a.min() < 0.5:           # already drawn on a transparent background
        return rgba
    other = np.maximum(r, b)
    key = np.clip((g - other - 0.08) / 0.30, 0, 1)
    rgba[..., 1] = np.where(g > other, other + (g - other) * (1 - key) * 0.25, g)
    rgba[..., 3] = 1 - key
    return rgba


def offset(base: np.ndarray, frame: np.ndarray) -> tuple[int, int]:
    """How far to roll `frame` (dy, dx) so its silhouette lies on `base`: the peak of their
    cross-correlation, looked for within SHIFT pixels."""
    corr = np.fft.irfft2(np.fft.rfft2(base) * np.conj(np.fft.rfft2(frame)), s=base.shape)
    h, w = base.shape
    near = np.full_like(corr, -np.inf)
    for ys in (slice(0, SHIFT + 1), slice(h - SHIFT, h)):
        for xs in (slice(0, SHIFT + 1), slice(w - SHIFT, w)):
            near[ys, xs] = corr[ys, xs]
    dy, dx = np.unravel_index(np.argmax(near), corr.shape)
    return (dy - h if dy > h // 2 else dy), (dx - w if dx > w // 2 else dx)


def sheet_frames(sheet: Path, cols: int, rows: int) -> list[np.ndarray]:
    """The cells of a drawn sheet as float RGBA frames, each pulled onto the first one."""
    image = np.asarray(Image.open(sheet).convert('RGBA'))
    h, w = image.shape[0] // rows, image.shape[1] // cols
    frames = [cut_out(image[y * h:(y + 1) * h, x * w:(x + 1) * w]) for y in range(rows) for x in range(cols)]
    for i in range(1, len(frames)):
        frames[i] = np.roll(frames[i], offset(frames[0][..., 3], frames[i][..., 3]), axis=(0, 1))
    return frames


def layer_frame(layer, size: tuple[int, int]) -> np.ndarray:
    """One frame of work.psd on the full canvas, shown or hidden: a layer, or a group flattened."""
    canvas = Image.new('RGBA', size)
    left, top = max(layer.left, 0), max(layer.top, 0)
    right, bottom = min(layer.right, size[0]), min(layer.bottom, size[1])
    if right > left and bottom > top:
        if layer.is_group():
            image = layer.composite(viewport=(left, top, right, bottom), layer_filter=lambda _: True)
        elif (image := layer.topil()) is not None:
            image = image.convert('RGBA').crop((left - layer.left, top - layer.top, right - layer.left, bottom - layer.top))
        if image is not None:
            canvas.alpha_composite(image.convert('RGBA'), (left, top))
    return np.asarray(canvas).astype(np.float32) / 255


def frame_order(layer) -> float:
    number = re.search(r'\d+', layer.name)
    return float(number.group()) if number else float('inf')


def psd_frames(path: Path) -> dict[str, list[np.ndarray]]:
    """Every animation in work.psd: its top-level groups, frames ordered by the number in the
    layer name (unnumbered ones follow, bottom to top)."""
    psd = PSDImage.open(path)
    found = {}
    for group in psd:
        if group.is_group() and len(group):
            found[group.name.strip().lower()] = [layer_frame(layer, psd.size) for layer in sorted(group, key=frame_order)]
    return found


def animate(frames: list[np.ndarray], out: Path, ms: int) -> str:
    seen = np.max([f[..., 3] for f in frames], axis=0) > 0.1
    ys, xs = np.where(seen)
    if not len(ys):
        raise ValueError(f'{out.stem}: nothing drawn')
    top, bottom, left, right = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
    side = max(bottom - top, right - left)
    pad = round(side * 0.04)
    stills = []
    for f in frames:
        f = f.copy()
        f[..., :3] *= f[..., 3:]                       # premultiply: no fringe when scaled
        canvas = np.zeros((side + pad * 2, side + pad * 2, 4), np.float32)
        y0 = pad + side - (bottom - top)               # stand on the bottom edge
        x0 = pad + (side - (right - left)) // 2
        canvas[y0:y0 + bottom - top, x0:x0 + right - left] = f[top:bottom, left:right]
        small = np.asarray(Image.fromarray((canvas * 255).round().astype(np.uint8), 'RGBa')
                           .resize((SIZE, SIZE), Image.LANCZOS).convert('RGBA'))
        stills.append(Image.fromarray(small))
    out.parent.mkdir(parents=True, exist_ok=True)
    stills[0].save(out, save_all=True, append_images=stills[1:], duration=ms, loop=0,
                   quality=92, method=6, exact=False)
    return f'{out.relative_to(ROOT)}  {len(stills)} frames, {ms} ms each'


def clear(sheet: Path, saturation: float) -> str:
    """Take in a sheet as drawn: rewrite the green-screen PNG with a transparent background and
    its colours toned down to match the rest of the player. After this the PNG is what the
    animation shows, so it can be retouched as is; a sheet already transparent is left alone."""
    image = np.asarray(Image.open(sheet).convert('RGBA'))
    if image[..., 3].min() < 128:
        return f'{sheet.relative_to(ROOT)}  already transparent'
    rgba = cut_out(image)
    grey = rgba[..., :3] @ np.array([0.2126, 0.7152, 0.0722], np.float32)
    rgba[..., :3] = np.clip(grey[..., None] + (rgba[..., :3] - grey[..., None]) * saturation, 0, 1)
    Image.fromarray((rgba * 255).round().astype(np.uint8)).save(sheet)
    return f'{sheet.relative_to(ROOT)}  background removed, saturation x{saturation}'


def folder(who: str) -> Path:
    return ROOT / 'characters' / who / 'image/work'


def sheets(who: str) -> dict[str, Path]:
    found = {p.stem: p for p in folder(who).glob('*.png')}
    return {name: found[name] for name in sorted(found, key=lambda n: (ORDER.index(n) if n in ORDER else len(ORDER), n))}


def export_psd(who: str, cols: int, rows: int, force: bool) -> str:
    """work.psd for retouching: a group per animation, its frames stacked as layers 1, 2, 3...
    on one canvas the size of a cell, so a frame can be compared with the next by hiding it."""
    path = folder(who) / 'work.psd'
    if path.exists() and not force:
        return f'{path.relative_to(ROOT)}  kept: it already exists (--force redraws it from the PNG sheets)'
    drawn = {name: sheet_frames(sheet, cols, rows) for name, sheet in sheets(who).items()}
    if not drawn:
        return f'{folder(who).relative_to(ROOT)}  no sheets'
    height, width = next(iter(drawn.values()))[0].shape[:2]
    psd = PSDImage.new('RGBA', (width, height), color=(0, 0, 0, 0), depth=8)
    for index, (name, frames) in enumerate(reversed(drawn.items())):      # first animation on top
        group = Group.new(psd, name)
        for number, frame in enumerate(frames, 1):
            image = Image.fromarray((frame * 255).round().astype(np.uint8))
            box = image.getchannel('A').getbbox() or (0, 0, 1, 1)
            PixelLayer.frompil(image.crop(box), group, str(number), top=box[1], left=box[0])
        group.visible = index == len(drawn) - 1
    psd.save(path)
    return f'{path.relative_to(ROOT)}  {", ".join(f"{name} x{len(frames)}" for name, frames in drawn.items())}'


def main():
    ap = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    ap.add_argument('character', help='a character folder, or all')
    ap.add_argument('names', nargs='*', help='animations to build (default: all of them)')
    ap.add_argument('--grid', default='2x2', help='columns x rows of a sheet (default 2x2)')
    ap.add_argument('--ms', type=int, default=260, help='how long each frame shows')
    ap.add_argument('--saturation', type=float, default=SATURATION,
                    help=f'with --transparent: colour strength kept, 1 = as drawn (default {SATURATION})')
    ap.add_argument('--changed', action='store_true', help='only what was saved after its animation was built')
    ap.add_argument('--transparent', action='store_true',
                    help='first take in green-screen PNG sheets: transparent background, colours toned down')
    ap.add_argument('--psd', action='store_true', help='write work.psd from the PNG sheets, then build')
    ap.add_argument('--force', action='store_true', help='with --psd: replace an existing work.psd')
    ap.add_argument('--watch', action='store_true', help='keep running and rebuild whatever gets saved')
    args = ap.parse_args()
    cols, rows = (int(n) for n in args.grid.lower().split('x'))
    everyone = sorted(p.parent.name for p in (ROOT / 'characters').glob('*/character.json'))
    if args.character != 'all' and args.character not in everyone:
        raise SystemExit(f'unknown character {args.character}')
    people = everyone if args.character == 'all' else [args.character]

    if args.transparent:
        for who in people:
            for sheet in sheets(who).values():
                print(clear(sheet, args.saturation), flush=True)
    if args.psd:
        for who in people:
            print(export_psd(who, cols, rows, args.force), flush=True)

    layered: dict[Path, tuple[float, dict]] = {}       # work.psd by save time, read once per save

    def run(changed: bool) -> int:
        built = 0
        for who in people:
            target = ROOT / 'characters' / who / 'generated/work'
            psd = folder(who) / 'work.psd'
            try:
                drawn = {}
                if psd.is_file():
                    saved = psd.stat().st_mtime
                    if layered.get(psd, (None,))[0] != saved:
                        layered[psd] = (saved, psd_frames(psd))
                    drawn = layered[psd][1]
                names = list(drawn) + [n for n in sheets(who) if n not in drawn]
                missing = [n for n in args.names if n not in names]
                if missing:
                    raise SystemExit(f'{who} has no {", ".join(missing)}')
                for name in args.names or names:
                    source = psd if name in drawn else sheets(who)[name]
                    out = target / f'{name}.webp'
                    if changed and out.is_file() and out.stat().st_mtime >= source.stat().st_mtime:
                        continue
                    frames = drawn[name] if name in drawn else sheet_frames(source, cols, rows)
                    print(animate(frames, out, args.ms) + f'  from {source.name}', flush=True)
                    built += 1
            except (OSError, ValueError) as exc:        # a half-saved file: the next save retries
                if not args.watch:
                    raise
                print(f'{who}: {exc}', flush=True)
        return built

    if not run(args.changed or args.watch) and not args.watch:
        print('nothing to rebuild' if args.changed else 'nothing to build')
    if args.watch:
        print('Watching image/work for saved sheets and work.psd. Refresh the player after a rebuild; '
              'close this window to stop.', flush=True)
        while True:
            time.sleep(2)
            run(True)


if __name__ == '__main__':
    main()
