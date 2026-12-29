"""Final-stage post-processing: EXIF orientation, fit, background and encoding."""
from __future__ import annotations

import io
from dataclasses import dataclass

from PIL import Image, ImageOps

from . import limits
from .errors import DecodeError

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
    """Return a size x size RGBA image laid out with contain or cover.

    contain never upscales; alpha is composited (not used as a mask) so
    semi-transparent pixels keep their exact colour and opacity.
    """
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
        # Guard against rounding making a side smaller than the canvas:
        # crop() pads with black outside the image, so clamp explicitly.
        box = (left, top, min(left + size, nw), min(top + size, nh))
        cropped = resized.crop(box)
        if cropped.size != (size, size):
            canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
            canvas.alpha_composite(cropped)
            return canvas
        return cropped

    # contain (default): never upscale small sources
    scale = min(1.0, size / max(w, h))
    nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
    if (nw, nh) != (w, h):
        im = im.resize((nw, nh), _RESAMPLE)
    canvas = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    canvas.alpha_composite(im, dest=((size - nw) // 2, (size - nh) // 2))
    return canvas


def _quality(value: int | None, default: int) -> int:
    if value is None:
        return default
    return max(1, min(int(value), 100))


def encode(
    im: Image.Image,
    fmt: str,
    *,
    quality: int | None = None,
    lossless_webp: bool = False,
) -> Encoded:
    fmt = fmt.lower()
    if fmt in ("jpg", "jpeg"):
        rgb = Image.new("RGB", im.size, (255, 255, 255))
        if im.mode == "RGBA":
            rgb.paste(im, mask=im.getchannel("A"))
        else:
            rgb = im.convert("RGB")
        buf = io.BytesIO()
        # 4:4:4 chroma keeps thin CAD/line-art edges from smearing.
        rgb.save(
            buf, format="JPEG", quality=_quality(quality, 85),
            subsampling=0, progressive=True, optimize=True,
        )
        return Encoded(buf.getvalue(), "image/jpeg", im.width, im.height)
    if fmt == "webp":
        buf = io.BytesIO()
        kwargs: dict = {"format": "WEBP"}
        if lossless_webp:
            kwargs["lossless"] = True
        else:
            kwargs["quality"] = _quality(quality, 80)
        im.save(buf, **kwargs)
        return Encoded(buf.getvalue(), "image/webp", im.width, im.height)
    buf = io.BytesIO()
    im.save(buf, format="PNG", optimize=True)
    return Encoded(buf.getvalue(), "image/png", im.width, im.height)


def finalize(
    im: Image.Image,
    *,
    size: int,
    fit: str,
    fmt: str,
    quality: int | None = None,
    lossless_webp: bool = False,
) -> Encoded:
    im = _fix_orientation(im)
    if not limits.pixel_budget_ok(im.width, im.height):
        raise DecodeError(
            f"decoded image exceeds pixel budget ({im.width}x{im.height})"
        )
    squared = fit_image(im, size, fit)
    return encode(squared, fmt, quality=quality, lossless_webp=lossless_webp)
