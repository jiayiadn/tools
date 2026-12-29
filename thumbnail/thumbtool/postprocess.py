"""Final-stage post-processing: EXIF orientation, fit, background and encoding."""

from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageOps

from . import limits

_RESAMPLE = Image.Resampling.LANCZOS


@dataclass
class Encoded:
    data: bytes
    mime: str
    width: int
    height: int


def _fix_orientation(im: Image.Image) -> Image.Image:
    try:
        if im.getexif():
            return ImageOps.exif_transpose(im)
    except Exception:
        pass
    return im


def fit_image(im: Image.Image, size: int, fit: str) -> Image.Image:
    """Return a size x size RGBA image laid out with contain or cover."""
    im = im.convert("RGBA")
    w, h = im.size
    if w < 1 or h < 1:
        return Image.new("RGBA", (size, size), (0, 0, 0, 0))

    if fit == "cover":
        scale = size / min(w, h)
        nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
        resized = im.resize((nw, nh), _RESAMPLE)
        left = (nw - size) // 2
        top = (nh - size) // 2
        return resized.crop((left, top, left + size, top + size))

    # contain (default)
    scale = size / max(w, h)
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    if (nw, nh) != (w, h):
        im = im.resize((nw, nh), _RESAMPLE)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.paste(im, ((size - nw) // 2, (size - nh) // 2), im)
    return canvas


def encode(im: Image.Image, fmt: str) -> Encoded:
    fmt = fmt.lower()
    if fmt in ("jpg", "jpeg"):
        rgb = Image.new("RGB", im.size, (255, 255, 255))
        if im.mode == "RGBA":
            rgb.paste(im, mask=im.getchannel("A"))
        else:
            rgb = im.convert("RGB")
        buf = io.BytesIO()
        rgb.save(buf, format="JPEG", quality=85)
        return Encoded(buf.getvalue(), "image/jpeg", im.width, im.height)
    if fmt == "webp":
        buf = io.BytesIO()
        im.save(buf, format="WEBP", quality=80)
        return Encoded(buf.getvalue(), "image/webp", im.width, im.height)
    buf = io.BytesIO()
    im.save(buf, format="PNG")
    return Encoded(buf.getvalue(), "image/png", im.width, im.height)


def finalize(im: Image.Image, *, size: int, fit: str, fmt: str) -> Encoded:
    im = _fix_orientation(im)
    squared = fit_image(im, size, fit)
    return encode(squared, fmt)
