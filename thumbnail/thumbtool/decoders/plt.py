"""HP-GL / HP-GL2 (.plt) decoder.

Two real-world families exist:

* HP-GL/2 files start with ``ESC%0B`` and are handled by ezdxf's hpgl2 add-on
  (pixmap first, SVG -> resvg as fallback).
* Legacy HP-GL text files start with ``IN;`` and use ``VS``/``PW``/``WU`` and
  space- or comma-separated ``PU``/``PD`` coordinates. ezdxf's HP-GL/2 parser
  cannot read them, so they are drawn directly with Pillow.
"""
from __future__ import annotations

import io
import re
from pathlib import Path

from PIL import Image, ImageDraw

from .. import limits
from ..errors import DecodeError

_ESC_HPGL2 = b"\x1b%0B"
_CMD = re.compile(r"^\s*([A-Za-z]{2})\s*(.*)$", re.S)
_NUM = re.compile(r"[-+]?\d*\.?\d+")
_INK = (31, 37, 46, 255)


def _parse_hpgl(data: bytes):
    """Return (segments, points) for legacy HP-GL pen-move commands."""
    try:
        text = data.decode("latin-1")
    except Exception:
        return [], []
    segments: list[tuple[tuple[float, float], tuple[float, float]]] = []
    points: list[tuple[float, float]] = []
    current: tuple[float, float] | None = None
    pen_down = False

    for token in text.split(";"):
        m = _CMD.match(token)
        if not m:
            continue
        cmd, args = m.group(1).upper(), m.group(2)
        if cmd in ("PU", "PD", "PA"):
            nums = _NUM.findall(args)
            pairs = [
                (float(nums[i]), float(nums[i + 1]))
                for i in range(0, len(nums) - 1, 2)
            ]
            if cmd == "PU":
                pen_down = False
            elif cmd == "PD":
                pen_down = True
            for pt in pairs:
                points.append(pt)
                if pen_down and current is not None:
                    segments.append((current, pt))
                current = pt
    return segments, points


def _render_hpgl(data: bytes, size: int) -> Image.Image | None:
    segments, points = _parse_hpgl(data)
    if not segments or not points:
        return None
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    min_x, max_x, min_y, max_y = min(xs), max(xs), min(ys), max(ys)
    span = max(max_x - min_x, max_y - min_y, 1.0)

    canvas = min(max(size * 2, 128), 2048)
    pad = canvas * 0.06
    scale = (canvas - 2 * pad) / span

    img = Image.new("RGBA", (canvas, canvas), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    width = max(1, canvas // 256)
    for (x0, y0), (x1, y1) in segments:
        draw.line(
            [
                (pad + (x0 - min_x) * scale, pad + (max_y - y0) * scale),
                (pad + (x1 - min_x) * scale, pad + (max_y - y1) * scale),
            ],
            fill=_INK,
            width=width,
        )
    return img


def _ezdxf_render(data: bytes, size: int) -> Image.Image | None:
    from ezdxf.addons.hpgl2 import api as hpgl2

    # Primary: HP-GL/2 -> PNG pixmap (dpi high enough for a small drawing to be legible)
    try:
        px = hpgl2.to_pixmap(data, dpi=300, fmt="png")
        if px and len(px) > 64:
            im = Image.open(io.BytesIO(px))
            im.load()
            return im.convert("RGBA")
    except Exception:
        pass

    # Fallback: HP-GL/2 -> SVG -> resvg
    try:
        svg = hpgl2.to_svg(data)
        if svg:
            import resvg_py

            png = resvg_py.svg_to_bytes(svg_string=svg, width=max(size * 2, 64))
            if png:
                im = Image.open(io.BytesIO(png))
                im.load()
                return im.convert("RGBA")
    except Exception:
        pass
    return None


def decode(path: str, size: int) -> Image.Image:
    data = Path(path).read_bytes()
    if not data:
        raise DecodeError("empty plt file")
    if len(data) > limits.MAX_SVG_BYTES:
        raise DecodeError("plt source too large")

    is_hpgl2 = data.startswith(b"\x1b%")
    if not is_hpgl2:
        # Legacy HP-GL: draw directly instead of forcing an HP-GL/2 prefix onto
        # data the ezdxf parser cannot understand.
        img = _render_hpgl(data, size)
        if img is not None:
            return img
        data = _ESC_HPGL2 + data

    img = _ezdxf_render(data, size)
    if img is not None:
        return img
    if not is_hpgl2:
        raise DecodeError("hpgl produced no image (not HP-GL/2 data?)")
    img = _render_hpgl(data[4:], size)
    if img is not None:
        return img
    raise DecodeError("hpgl produced no image")
