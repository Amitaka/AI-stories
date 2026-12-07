"""Turn tools/launcher/icon.png into the launcher's .ico and the player's favicon.

From 32 px up the icon is the lower-left 7/8 of the picture, the framing the artist chose for
the desktop: it keeps the face up and to the right, so the arrow Windows draws over the
bottom-left corner of a shortcut lands on the hand and sleeve, not the eyes or mouth.
Below that it is a close-up with the face in the middle, so it stays readable.

Usage: python make_icon.py [contact-sheet.png]
"""
import io
import struct
import sys
from pathlib import Path

from PIL import Image

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
SOURCE = HERE / 'icon.png'

# Crop boxes as fractions of the source (left, top, right, bottom).
# The artist's own framing for the desktop: the lower-left 7/8 of the picture.
DESKTOP = (0.0, 0.125, 0.875, 1.0)
# A close-up with the face in the middle, about 70% of the icon wide. These sizes show in list
# and details views and in the title bar, where the shortcut arrow is not a concern.
FACE = (0.145, 0.235, 0.715, 0.805)
SIZES = [(16, FACE), (20, FACE), (24, FACE), (32, DESKTOP), (40, DESKTOP), (48, DESKTOP),
         (64, DESKTOP), (128, DESKTOP), (256, DESKTOP)]


def render(source: Image.Image, size: int, box) -> Image.Image:
    w, h = source.size
    crop = source.crop((round(box[0] * w), round(box[1] * h), round(box[2] * w), round(box[3] * h)))
    return crop.resize((size, size), Image.LANCZOS)


def write_ico(path: Path, images) -> None:
    """Write PNG-compressed entries ourselves: Pillow's ICO writer only rescales one image."""
    blobs = []
    for image in images:
        buffer = io.BytesIO()
        image.save(buffer, 'PNG', optimize=True)
        blobs.append(buffer.getvalue())
    offset = 6 + 16 * len(images)
    out = struct.pack('<HHH', 0, 1, len(images))
    for image, blob in zip(images, blobs):
        size = image.width % 256  # 256 is stored as 0
        out += struct.pack('<BBBBHHII', size, size, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    path.write_bytes(out + b''.join(blobs))


def main() -> None:
    source = Image.open(SOURCE).convert('RGBA')
    images = [render(source, size, box) for size, box in SIZES]
    write_ico(HERE / 'app.ico', images)
    public = ROOT / 'app' / 'web' / 'public'
    write_ico(public / 'favicon.ico', [image for image in images if image.width <= 64])
    render(source, 256, DESKTOP).save(public / 'icon-256.png', optimize=True)
    if len(sys.argv) > 1:
        sheet = Image.new('RGBA', (sum(i.width + 12 for i in images) + 12, 280), (40, 40, 48, 255))
        x = 12
        for image in images:
            sheet.paste(image, (x, 12))
            if image.width <= 64:  # the same icon as a shortcut: a white box where the arrow goes
                arrow = max(8, round(image.width * 0.36))
                sheet.paste(image, (x, 100))
                sheet.paste((255, 255, 255, 255), (x, 100 + image.width - arrow, x + arrow, 100 + image.width))
            x += image.width + 12
        sheet.save(sys.argv[1])
    print('wrote', HERE / 'app.ico', public / 'favicon.ico', public / 'icon-256.png')


if __name__ == '__main__':
    main()
