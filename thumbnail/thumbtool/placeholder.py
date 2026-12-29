"""Placeholder card for unsupported / broken files (never fail with no image)."""
from __future__ import annotations

import io
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont

from . import limits, postprocess

_BG = (243, 244, 246, 255)
_BORDER = (209, 213, 219, 255)
_FG = (55, 65, 81, 255)
_SUB = (156, 163, 175, 255)

_FONT_CANDIDATES = (
    r"C:\Windows\Fonts\msyhbd.ttc",
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\segoeuib.ttf",
    r"C:\Windows\Fonts\segoeui.ttf",
    r"C:\Windows\Fonts\arialbd.ttf",
    r"C:\Windows\Fonts\arial.ttf",
)


def _font(size: int) -> ImageFont.ImageFont:
    size = max(size, 6)
    for path in _FONT_CANDIDATES:
        try:
            return ImageFont.truetype(path, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size=size)
    except Exception:
        return ImageFont.load_default()


def _text_center(draw: ImageDraw.ImageDraw, box, text: str, font, fill) -> None:
    x0, y0, x1, y1 = box
    try:
        l, t, r, b = draw.textbbox((0, 0), text, font=font)
        tw, th = r - l, b - t
        draw.text(((x0 + x1 - tw) / 2 - l, (y0 + y1 - th) / 2 - t), text, font=font, fill=fill)
    except Exception:
        draw.text((x0, y0), text, font=font, fill=fill)


def _label_for(ext: str) -> str:
    ext = (ext or "").strip().lstrip(".").upper()
    if not ext:
        return "?"
    label = "." + ext
    if len(label) > 7:
        label = "." + ext[:5] + "…"
    return label


@lru_cache(maxsize=64)
def _render_png(ext: str, size: int) -> bytes:
    # Honour the requested size even at the lower bound (no silent 32px floor).
    s = max(int(size), limits.MIN_SIZE)
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    m = max(2, s // 16)
    radius = max(4, s // 8)
    d.rounded_rectangle([m, m, s - m, s - m], radius=radius, fill=_BG, outline=_BORDER, width=max(1, s // 128))

    label = _label_for(ext)
    main_font = _font(int(s * 0.24))
    sub_font = _font(int(s * 0.10))
    _text_center(d, (0, int(s * 0.18), s, int(s * 0.66)), label, main_font, _FG)
    _text_center(d, (0, int(s * 0.66), s, int(s * 0.86)), "no preview", sub_font, _SUB)

    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def placeholder_image(ext: str, size: int) -> Image.Image:
    im = Image.open(io.BytesIO(_render_png(ext.lower(), int(size))))
    im.load()
    return im.convert("RGBA")


@lru_cache(maxsize=64)
def _encode_cached(ext: str, size: int, fmt: str, quality: int | None, lossless_webp: bool) -> postprocess.Encoded:
    return postprocess.encode(
        placeholder_image(ext, size), fmt, quality=quality, lossless_webp=lossless_webp
    )


def placeholder_bytes(
    ext: str, size: int, fmt: str, *, quality: int | None = None, lossless_webp: bool = False
) -> postprocess.Encoded:
    return _encode_cached(ext.lower(), int(size), fmt.lower(), quality, lossless_webp)


def normalize_size(size: int) -> int:
    try:
        size = int(size)
    except Exception:
        size = limits.DEFAULT_SIZE
    return max(limits.MIN_SIZE, min(size, limits.MAX_SIZE))
