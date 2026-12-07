"""Pictures inside a fetched chapter: saved beside the text, with a mark where each one stood.

Python 3.10+, standard library only. Shared by kakuyomu.py and syosetu.py. A parser leaves
`slot(n)` in the body for the n-th <img> it met; `place` downloads the pictures worth reading
and turns each slot into a mark (or nothing, for decoration).
"""
from __future__ import annotations

import ipaddress
import re
import struct
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

FOLDER = 'img'
MARK = '［原文附圖：{}］'
MISSING = MARK.format('取不到')
MAX_BYTES = 8 * 1024 * 1024
# Per chapter; a chapter with more is a picture gallery, not prose with figures.
MAX_IMAGES = 20
# Shorter edge below this is decoration (quote marks, rules, icons).
MIN_EDGE = 120
_SLOT = '\x00{}\x00'
_SLOT_RE = re.compile(r'\x00(\d+)\x00')


def slot(index: int) -> str:
    return f'\n\n{_SLOT.format(index)}\n\n'


def _check_url(url: str) -> None:
    parts = urlsplit(url)
    host = parts.hostname or ''
    literal = True
    try:
        ipaddress.ip_address(host)
    except ValueError:
        literal = False
    if (parts.scheme != 'https' or parts.username or parts.password or parts.port not in (None, 443)
            or literal or '.' not in host or host.endswith(('.local', '.localhost', '.internal'))):
        raise ValueError(f'Refusing image URL: {url}')


class _Redirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _download(url: str, user_agent: str, referer: str) -> bytes:
    _check_url(url)
    request = Request(url, headers={'User-Agent': user_agent, 'Referer': referer})
    with build_opener(_Redirects()).open(request, timeout=30) as response:
        data = response.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError('image too large')
    return data


def _kind(data: bytes) -> str | None:
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if data[:6] in (b'GIF87a', b'GIF89a'):
        return '.gif'
    if data[:4] == b'RIFF' and data[8:12] == b'WEBP':
        return '.webp'
    return None


def _size(data: bytes, ext: str) -> tuple[int, int] | None:
    """Width and height read from the header, or None when they cannot be read."""
    try:
        if ext == '.png':
            return struct.unpack('>II', data[16:24])
        if ext == '.gif':
            return struct.unpack('<HH', data[6:10])
        if ext == '.webp':
            form = data[12:16]
            if form == b'VP8X':
                return (int.from_bytes(data[24:27], 'little') + 1,
                        int.from_bytes(data[27:30], 'little') + 1)
            if form == b'VP8 ':
                width, height = struct.unpack('<HH', data[26:30])
                return width & 0x3fff, height & 0x3fff
            if form == b'VP8L':
                bits = int.from_bytes(data[21:25], 'little')
                return (bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1
            return None
        pos = 2
        while pos + 9 < len(data):
            if data[pos] != 0xff:
                return None
            marker = data[pos + 1]
            if marker in (0xd8, 0x01) or 0xd0 <= marker <= 0xd7:
                pos += 2
                continue
            length = struct.unpack('>H', data[pos + 2:pos + 4])[0]
            if 0xc0 <= marker <= 0xcf and marker not in (0xc4, 0xc8, 0xcc):
                height, width = struct.unpack('>HH', data[pos + 5:pos + 9])
                return width, height
            pos += 2 + length
    except struct.error:
        pass
    return None


def place(body: str, sources: list[str], out: Path, stem: str, *, page_url: str,
          user_agent: str) -> tuple[str, list[str]]:
    """Replace the slots in `body` and save the pictures as `out/img/<stem>_NN.<ext>`.

    Returns the body and the saved file names. A picture used more than once in the chapter, or
    with a short edge under MIN_EDGE, is decoration and leaves no mark. One that cannot be
    fetched leaves MISSING, so the reader still knows a picture stood there."""
    folder = out / FOLDER
    if folder.is_dir():
        for old in folder.glob(f'{stem}_*'):
            old.unlink(missing_ok=True)
    # A parser may leave out a block it met (an afterword, say); its pictures go with it.
    kept = {int(m[1]) for m in _SLOT_RE.finditer(body)}
    urls = {index: urljoin(page_url, src.strip()) for index, src in enumerate(sources) if index in kept}
    marks: dict[int, str] = {}
    saved: list[str] = []
    for index, url in urls.items():
        if list(urls.values()).count(url) > 1:
            continue
        if len(saved) >= MAX_IMAGES:
            marks[index] = MISSING
            continue
        try:
            if saved:
                time.sleep(0.5)
            data = _download(url, user_agent, page_url)
            ext = _kind(data)
            if not ext:
                raise ValueError('not an image')
        except (ValueError, URLError, OSError):
            marks[index] = MISSING
            continue
        size = _size(data, ext)
        if size and min(size) < MIN_EDGE:
            continue
        name = f'{stem}_{len(saved) + 1:02d}{ext}'
        folder.mkdir(parents=True, exist_ok=True)
        (folder / name).write_bytes(data)
        saved.append(name)
        marks[index] = MARK.format(f'{FOLDER}/{name}')
    body = _SLOT_RE.sub(lambda m: marks.get(int(m[1]), ''), body)
    return re.sub(r'\n{3,}', '\n\n', body).strip('\n\t '), saved


def drop(body: str) -> str:
    """The body with its slots removed, for callers that do not keep pictures."""
    return re.sub(r'\n{3,}', '\n\n', _SLOT_RE.sub('', body)).strip('\n\t ')
