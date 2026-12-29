"""Raster decoders: jpeg / png / tiff via Pillow."""

from __future__ import annotations

from PIL import Image, ImageOps

from .. import limits
from ..errors import DecodeError

Image.MAX_IMAGE_PIXELS = limits.MAX_IMAGE_PIXELS


def _open(path: str) -> Image.Image:
    try:
        return Image.open(path)
    except Exception as exc:  # Pillow raises many exception types for broken files
        raise DecodeError(f"pillow cannot open: {exc}") from exc


def decode(path: str, size: int) -> Image.Image:
    """Decode a raster image to RGBA.

    JPEG uses Pillow's DCT `draft()` fast path so a 4000px photo decodes at ~1/4 scale
    (equivalent to SageThumbs' "head preview" idea: avoid full-size decode when possible).
    """
    im = _open(path)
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
        raise DecodeError(f"pillow decode failed: {exc}") from exc