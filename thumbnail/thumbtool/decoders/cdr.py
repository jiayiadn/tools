"""CorelDRAW (.cdr) decoder: extract the embedded preview image.

There is no usable pure-Python CDR parser, so this follows SageThumbs 2K's
"embedded preview first" approach:

1. CDR X4+  -> ZIP package, preview at ``previews/thumbnail.png`` or
               ``metadata/thumbnails/page1.bmp`` (BMP for X4/X5).
2. CDR <= X3 -> RIFF container with a ``DISP`` chunk holding a CF_DIB bitmap.
3. Last resort -> scan the raw bytes for an embedded PNG / JPEG and pick the
   largest valid one.
"""

from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path

from PIL import Image

from .. import limits
from ..errors import DecodeError

ZIP_CANDIDATES = (
    "previews/thumbnail.png",
    "previews/page1.png",
    "previews/thumbnail.bmp",
    "metadata/thumbnails/page1.bmp",
    "metadata/thumbnails/thumbnail.bmp",
    "preview.png",
    "thumbnail.png",
)

_PNG_SIG = b"\x89PNG\r\n\x1a\n"


def _open_bytes(data: bytes) -> Image.Image | None:
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
        if im.width < 1 or im.height < 1:
            return None
        return im.convert("RGBA")
    except Exception:
        return None


def _from_zip(path: str) -> Image.Image | None:
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        return None
    with zf:
        names = zf.namelist()
        lower = {n.lower(): n for n in names}
        for cand in ZIP_CANDIDATES:
            name = lower.get(cand.lower())
            if not name:
                continue
            try:
                info = zf.getinfo(name)
                if info.file_size > limits.MAX_CDR_ENTRY:
                    continue
                img = _open_bytes(zf.read(name))
                if img is not None:
                    return img
            except Exception:
                continue
        # any png under previews/ or metadata/thumbnails/
        for low, original in lower.items():
            if low.startswith(("previews/", "metadata/thumbnails/")) and low.endswith(
                (".png", ".bmp", ".jpg", ".jpeg")
            ):
                try:
                    if zf.getinfo(original).file_size > limits.MAX_CDR_ENTRY:
                        continue
                    img = _open_bytes(zf.read(original))
                    if img is not None:
                        return img
                except Exception:
                    continue
    return None


def _dib_to_image(dib: bytes) -> Image.Image | None:
    """Wrap a BITMAPINFOHEADER (CF_DIB payload) into a BMP file and decode with Pillow."""
    if len(dib) < 40:
        return None
    try:
        bi_size, bi_width, bi_height, _planes, bit_count, _comp = struct.unpack_from(
            "<IiiHHI", dib, 0
        )
    except struct.error:
        return None
    if bi_size < 40 or bi_width <= 0 or bi_width > 20000 or abs(bi_height) > 20000:
        return None
    try:
        clr_used = struct.unpack_from("<I", dib, 32)[0]
    except struct.error:
        clr_used = 0
    n_colors = (clr_used or (1 << bit_count)) if bit_count <= 8 else clr_used
    off_bits = 14 + bi_size + n_colors * 4
    file_size = 14 + len(dib)
    header = b"BM" + struct.pack("<IHHI", file_size, 0, 0, off_bits)
    return _open_bytes(header + dib)


def _from_riff(path: str) -> Image.Image | None:
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    start = 0
    while True:
        idx = data.find(b"DISP", start)
        if idx < 0 or idx + 8 > len(data):
            return None
        start = idx + 4
        try:
            size = struct.unpack_from("<I", data, idx + 4)[0]
        except struct.error:
            continue
        if size <= 8 or idx + 8 + size > len(data):
            continue
        payload = data[idx + 8 : idx + 8 + size]
        # First 4 bytes are the CF_DIB clipboard format tag (usually 0 or 8);
        # the rest is a BITMAPINFOHEADER.
        for skip in (4, 0):
            img = _dib_to_image(payload[skip:])
            if img is not None:
                return img
    return None


def _scan_embedded(path: str) -> Image.Image | None:
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    candidates: list[bytes] = []

    # PNG chunks
    pos = 0
    while True:
        pos = data.find(_PNG_SIG, pos)
        if pos < 0:
            break
        end = data.find(b"IEND\xaeB`\x82", pos)
        if end > 0:
            candidates.append(data[pos : end + 8])
            pos = end + 8
        else:
            pos += 8

    # JPEG chunks (largest embedded jpeg)
    pos = 0
    while True:
        pos = data.find(b"\xff\xd8\xff", pos)
        if pos < 0:
            break
        end = data.find(b"\xff\xd9", pos + 3)
        if end > 0:
            candidates.append(data[pos : end + 2])
            pos = end + 2
        else:
            break

    candidates.sort(key=len, reverse=True)
    for blob in candidates[:8]:
        if len(blob) > limits.MAX_CDR_ENTRY:
            continue
        img = _open_bytes(blob)
        if img is not None:
            return img
    return None


def decode(path: str, size: int) -> Image.Image:
    with open(path, "rb") as f:
        head = f.read(12)

    if head[:4] == b"PK\x03\x04":
        img = _from_zip(path)
        if img is not None:
            return img
    elif head[:4] == b"RIFF":
        img = _from_riff(path)
        if img is not None:
            return img

    img = _scan_embedded(path)
    if img is not None:
        return img
    raise DecodeError("no embedded preview found in cdr")