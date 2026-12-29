"""Raster decoders: jpeg / png / tiff via Pillow."""
from __future__ import annotations

import struct
from pathlib import Path

from PIL import Image, ImageOps

from .. import limits
from ..errors import DecodeError

_TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8}


def _open(path: str) -> Image.Image:
    try:
        im = Image.open(path)
    except Exception as exc:  # Pillow raises many exception types for broken files
        raise DecodeError(f"pillow cannot open: {exc}") from exc
    # Explicit per-image budget instead of mutating Pillow's process-wide
    # Image.MAX_IMAGE_PIXELS (which would also affect the host application and
    # would differ inside worker subprocesses).
    if not limits.pixel_budget_ok(im.width, im.height):
        raise DecodeError(
            f"image exceeds pixel budget ({im.width}x{im.height})"
        )
    return im


def _tiff_ifd(data: bytes, off: int, bo: str) -> dict[int, tuple[int, int, bytes]]:
    """Parse one TIFF IFD into tag -> (type, count, raw value bytes)."""
    n = struct.unpack_from(bo + "H", data, off)[0]
    out: dict[int, tuple[int, int, bytes]] = {}
    for i in range(n):
        e = off + 2 + i * 12
        if e + 12 > len(data):
            return {}
        tag, typ, cnt = struct.unpack_from(bo + "HHI", data, e)
        size = _TYPE_SIZE.get(typ, 1) * cnt
        val = data[e + 8 : e + 12]
        if size > 4:
            o = struct.unpack(bo + "I", val)[0]
            val = data[o : o + size]
        out[tag] = (typ, cnt, val)
    return out


def _ifd_values(entry, bo: str):
    typ, cnt, val = entry
    unpack_as = {3: "H", 4: "I", 1: "B"}.get(typ)
    if unpack_as is None:
        return None
    step = struct.calcsize(bo + unpack_as)
    usable = val[: (len(val) // step) * step]
    try:
        return struct.unpack(bo + ("%d" % (len(usable) // step)) + unpack_as, usable)
    except struct.error:
        return None


def _tiff_compat(path: str) -> Image.Image | None:
    """Read an uncompressed *multichannel* TIFF that Pillow rejects.

    Real-world CMYK+alpha (5 samples/pixel, photometric=5) TIFFs hit
    "unknown pixel mode" in Pillow's OPEN_INFO table. Strip data is still
    plain interleaved bytes, so we can split channels and let Pillow's C
    layer do the CMYK->RGB conversion.
    """
    try:
        p = Path(path)
        if p.stat().st_size > limits.MAX_TIFF_COMPAT_BYTES:
            return None
        data = p.read_bytes()
        if len(data) < 8 or data[:4] not in (b"II*\x00", b"MM\x00*"):
            return None
        bo = "<" if data[:2] == b"II" else ">"
        off = struct.unpack_from(bo + "I", data, 4)[0]
        ifd = _tiff_ifd(data, off, bo)
        if not ifd:
            return None
        vals = {tag: _ifd_values(e, bo) for tag, e in ifd.items()}

        def one(tag, default=None):
            v = vals.get(tag)
            return v[0] if v else default

        width, height = one(0x0100), one(0x0101)
        spp = one(0x0115, 1)
        compression = one(0x0103, 1)
        planar = one(0x011C, 1)
        photometric = one(0x0106, 1)
        strips, counts = vals.get(0x0111), vals.get(0x0117)
        if not (width and height and spp and spp > 3 and compression == 1 and planar == 1):
            return None
        if strips is None or counts is None or len(strips) != len(counts):
            return None
        if not limits.pixel_budget_ok(width, height):
            return None
        bits = vals.get(0x0102)
        if bits and any(b != 8 for b in bits):
            return None
        raw = b"".join(data[o : o + c] for o, c in zip(strips, counts))
        need = width * height * spp
        if len(raw) < need:
            return None
        raw = raw[:need]

        # De-interleave channels using C-level extended slices.
        def channel(i: int) -> bytes:
            return raw[i::spp]

        if photometric == 5 and spp >= 4:   # CMYK (+alpha)
            cmyk = bytearray(width * height * 4)
            for i in range(4):
                cmyk[i::4] = channel(i)
            rgb = Image.frombytes("CMYK", (width, height), bytes(cmyk)).convert("RGB")
        else:
            rgb_ = bytearray(width * height * 3)
            for i in range(3):
                rgb_[i::3] = channel(i)
            rgb = Image.frombytes("RGB", (width, height), bytes(rgb_))
        out = rgb.convert("RGBA")
        if spp >= 5:
            out.putalpha(Image.frombytes("L", (width, height), channel(4)))
        return out
    except Exception:
        return None


def decode(path: str, size: int) -> Image.Image:
    """Decode a raster image to RGBA.

    JPEG uses Pillow's DCT `draft()` fast path so a 4000px photo decodes at ~1/4 scale
    (equivalent to SageThumbs' "head preview" idea: avoid full-size decode when possible).
    """
    try:
        im = _open(path)
    except DecodeError as exc:
        compat = _tiff_compat(path)
        if compat is None:
            raise
        return compat
    kind = (im.format or "").upper()

    try:
        if kind == "JPEG":
            target = (max(size * 2, 64), max(size * 2, 64))
            try:
                im.draft("RGB", target)
            except Exception:
                pass
            im = ImageOps.exif_transpose(im)
            im.load()
            if im.mode in ("CMYK", "YCbCr", "LAB", "HSV"):
                im = im.convert("RGB")
            return im.convert("RGBA")

        if kind == "TIFF":
            try:
                im.seek(0)
            except Exception:
                pass
            im.load()
            return im.convert("RGBA")

        # PNG and other Pillow-supported images
        im = ImageOps.exif_transpose(im)
        im.load()
        return im.convert("RGBA")
    except Exception as exc:
        compat = _tiff_compat(path)
        if compat is not None:
            return compat
        raise DecodeError(f"pillow decode failed: {exc}") from exc
