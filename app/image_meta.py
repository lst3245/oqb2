"""Width, height, and a cache token for a question-image file.

Dashboard cards reserve each crop's box before the bytes arrive, and the
preview URL carries a token of the file's mtime and size. The token is not
an access check: a mismatch still sends the current file, just without a
long cache lifetime.

Only the header is read (PNG, GIF, JPEG). A process-wide cache remembers
the size for ``(asset id, mtime, size)`` so a page of crops stats the
files and rereads a header only when that file has changed.
"""
from __future__ import annotations

import os
import struct
import threading

_LOCK = threading.Lock()
# asset_id -> (mtime_ns, size, width, height, token)
_CACHE: dict = {}
_CACHE_MAX = 8192
# Give up on a JPEG whose start-of-frame sits further in than this.
_JPEG_SCAN_MAX = 2 * 1024 * 1024

# SOF0–SOF3, SOF5–SOF7, SOF9–SOF11, SOF13–SOF15. Not DHT (C4) or DAC (CC).
_JPEG_SOF = {
    0xC0, 0xC1, 0xC2, 0xC3,
    0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB,
    0xCD, 0xCE, 0xCF,
}


def clear_cache() -> None:
    """Drop the process cache. Tests use this; a restart does the same."""
    with _LOCK:
        _CACHE.clear()


def version_token(mtime_ns: int, size: int) -> str:
    """Short cache-buster. Changes when the file's mtime or length changes."""
    return f'{int(mtime_ns):x}-{int(size):x}'


def cache_control(asked, token) -> str:
    """``private`` so a shared proxy never stores an access-checked file.

    A ``v`` that still names this file may be kept for a week. Any other
    request (no token, or a token from before a replace) must revalidate,
    so a replaced file cannot sit in the browser under the old URL.
    """
    if asked and token and asked == token:
        return 'private, max-age=604800, immutable'
    return 'private, no-cache'


def file_token(path) -> str | None:
    """Token for the file now on disk, or None when it cannot be stat'd."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return version_token(getattr(st, 'st_mtime_ns', int(st.st_mtime * 1e9)), st.st_size)


def sheet_width_css(width: int | None, widest: int | None) -> str | None:
    """Plain CSS 2.1 ``width`` + ``max-width`` declarations for one crop sharing
    a sheet scale with ``widest``.

    Algebraically identical to ``min((width / widest) * 100%, width px)``
    without CSS math functions (``min()`` / ``calc()``), avoiding iOS Safari /
    WebKit replaced-element sizing quirks on ``<img>``.
    """
    if not width or not widest or width <= 0 or widest <= 0:
        return None
    w = int(width)
    mx = int(widest)
    if w >= mx:
        return f'width:100%; max-width:{w}px;'
    pct = (w / mx) * 100.0
    return f'width:{pct:.4f}%; max-width:{w}px;'


def apply_sheet_widths(image_lists) -> None:
    """Stamp ``width_css`` onto every sized ``{id, w, h, v}`` dict in one
    question sheet so the HTML arrives already scaled on first parse."""
    all_imgs = [im for lst in image_lists if lst for im in lst]
    widths = [im['w'] for im in all_imgs if im.get('w') and im['w'] > 0]
    if not widths:
        return
    widest = max(widths)
    for im in all_imgs:
        css = sheet_width_css(im.get('w'), widest)
        if css:
            im['width_css'] = css


def read_image_size(path) -> tuple[int, int] | None:
    """``(width, height)`` from the header, or None if the file is not a
    PNG, GIF, or JPEG we can recognise. Does not decode the pixels."""
    try:
        with open(path, 'rb') as fh:
            head = fh.read(24)
            if _is_png(head):
                return struct.unpack('>II', head[16:24])
            if _is_gif(head):
                return struct.unpack('<HH', head[6:10])
            if head[:2] == b'\xff\xd8':
                fh.seek(2)
                return _jpeg_size(fh)
    except OSError:
        return None
    return None


def image_info(asset_id, path) -> dict | None:
    """``{id, w, h, v}`` for a card ``<img>``.

    ``w`` and ``h`` are None when the file exists but the header is not a
    known image (the tag then omits the attributes). None when the file
    cannot be stat'd.
    """
    try:
        st = os.stat(path)
    except OSError:
        return None
    mtime_ns = getattr(st, 'st_mtime_ns', int(st.st_mtime * 1e9))
    size = st.st_size
    with _LOCK:
        hit = _CACHE.get(asset_id)
        if hit and hit[0] == mtime_ns and hit[1] == size:
            return {'id': asset_id, 'w': hit[2], 'h': hit[3], 'v': hit[4]}
    width, height = _pair(read_image_size(path))
    token = version_token(mtime_ns, size)
    with _LOCK:
        if asset_id not in _CACHE and len(_CACHE) >= _CACHE_MAX:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[asset_id] = (mtime_ns, size, width, height, token)
    return {'id': asset_id, 'w': width, 'h': height, 'v': token}


def _pair(size):
    if not size:
        return None, None
    width, height = size
    if not width or not height:
        return None, None
    return int(width), int(height)


def _is_png(head: bytes) -> bool:
    return len(head) >= 24 and head[:8] == b'\x89PNG\r\n\x1a\n' and head[12:16] == b'IHDR'


def _is_gif(head: bytes) -> bool:
    return len(head) >= 10 and head[:6] in (b'GIF87a', b'GIF89a')


def _jpeg_size(fh) -> tuple[int, int] | None:
    """Scan markers until a start-of-frame. Entropy data is not decoded."""
    read = 0
    while read < _JPEG_SCAN_MAX:
        marker = _next_marker(fh)
        if marker is None:
            return None
        read += 2
        if marker in _JPEG_SOF:
            seg = fh.read(7)
            if len(seg) < 7:
                return None
            height, width = struct.unpack('>HH', seg[3:7])
            if width and height:
                return int(width), int(height)
            return None
        # Standalone markers (TEM, RST0–7, SOI, EOI) have no length.
        if marker == 0x01 or 0xD0 <= marker <= 0xD9:
            continue
        ln = fh.read(2)
        if len(ln) < 2:
            return None
        seglen = struct.unpack('>H', ln)[0]
        if seglen < 2:
            return None
        fh.seek(seglen - 2, os.SEEK_CUR)
        read += seglen
    return None


def _next_marker(fh):
    byte = fh.read(1)
    while byte and byte != b'\xff':
        byte = fh.read(1)
    if not byte:
        return None
    while byte == b'\xff':
        byte = fh.read(1)
        if not byte:
            return None
    return byte[0]
