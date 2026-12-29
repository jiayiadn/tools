"""Embroidery (.dst) decoder via pyembroidery.

Tier 1: pyembroidery reads the stitch stream and writes a PNG.
Tier 2: draw the stitches directly with Pillow when Tier 1 yields nothing usable.
"""

from __future__ import annotations

import io

from PIL import Image, ImageDraw

from ..errors import DecodeError

# palette used when drawing stitches ourselves (DST has no colour table)
_PALETTE = [
    (31, 119, 180),
    (214, 39, 40),
    (44, 160, 44),
    (148, 103, 189),
    (255, 127, 14),
    (23, 190, 207),
    (140, 86, 75),
    (227, 119, 194),
]


def _blank(img: Image.Image) -> bool:
    """True if the image has no visible pixels."""
    try:
        alpha = img.getchannel("A")
        if alpha.getbbox() is None:
            return True
    except Exception:
        pass
    # bbox ignoring fully-transparent border
    try:
        return img.convert("RGB").getbbox() is None
    except Exception:
        return True


def _render_stitches(pat, size: int) -> Image.Image | None:
    stitches = getattr(pat, "stitches", None)
    if not stitches:
        return None
    # pyembroidery commands: STITCH=0? use constants safely
    import pyembroidery

    STITCH = pyembroidery.STITCH
    COLOR_CHANGE = getattr(pyembroidery, "COLOR_CHANGE", None)

    xs = [s[0] for s in stitches if s[2] == STITCH]
    ys = [s[1] for s in stitches if s[2] == STITCH]
    if not xs:
        return None
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    span = max(max_x - min_x, max_y - min_y, 1.0)
    canvas = max(size * 2, 64)
    pad = canvas * 0.08
    scale = (canvas - 2 * pad) / span

    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    color_idx = 0
    prev = None
    for st in stitches:
        x, y, cmd = st[0], st[1], st[2]
        if cmd != STITCH:
            if COLOR_CHANGE is not None and cmd == COLOR_CHANGE:
                color_idx += 1
            prev = None
            continue
        px = pad + (x - min_x) * scale
        py = pad + (y - min_y) * scale
        if prev is not None:
            draw.line([prev, (px, py)], fill=_PALETTE[color_idx % len(_PALETTE)] + (255,), width=2)
        prev = (px, py)
    return img


def decode(path: str, size: int) -> Image.Image:
    try:
        import pyembroidery

        pat = pyembroidery.read(str(path))
    except Exception as exc:
        raise DecodeError(f"pyembroidery cannot read dst: {exc}") from exc

    if pat is None:
        raise DecodeError("pyembroidery returned no pattern")

    # Tier 1: pyembroidery's own PNG writer
    try:
        buf = io.BytesIO()
        pyembroidery.write_png(pat, buf)
        data = buf.getvalue()
        if data:
            im = Image.open(io.BytesIO(data))
            im.load()
            im = im.convert("RGBA")
            if im.width > 1 and im.height > 1 and not _blank(im):
                return im
    except Exception:
        pass

    # Tier 2: draw stitches ourselves
    im = _render_stitches(pat, size)
    if im is not None:
        return im
    raise DecodeError("dst contains no drawable stitches")