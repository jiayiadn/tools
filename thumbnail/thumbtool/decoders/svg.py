"""SVG decoder via resvg (resvg-py binding).

resvg parses and rasterizes the document without executing scripts and without
fetching external resources, so untrusted SVG input is safe to render here.
The *rendered pixel count* is still bounded by us: resvg derives the second
edge from the SVG viewBox when only width/height is given, so an extreme aspect
ratio could otherwise allocate gigabytes of RGBA memory.
"""
from __future__ import annotations

import gzip
import io
import math
import re
from pathlib import Path

from PIL import Image

from .. import limits
from ..errors import DecodeError

_ROOT_TAG = re.compile(rb"<svg\b([^>]*)>", re.I)
_ROOT_TAG_S = re.compile(r"(<svg\b[^>]*?>)", re.I | re.S)
_UNIT_ATTR = re.compile(
    r"\b(width|height)\s*=\s*([\"'])\s*([0-9]*\.?[0-9]+)\s*(mm|cm|in|pt|pc|q)\s*\2", re.I
)
# CSS absolute lengths -> px at 96 dpi (resvg rejects physical units on the root svg)
_UNIT_PX = {"mm": 96 / 25.4, "cm": 96 / 2.54, "in": 96.0, "pt": 96 / 72, "pc": 16.0, "q": 96 / 101.6}


def _normalize_root_units(svg: str) -> str:
    """Convert root width/height physical units to px.

    CAD / pattern software commonly emits `width="50.377mm"`; resvg reports
    "SVG has an invalid size" for it even when a viewBox is present.
    """
    m = _ROOT_TAG_S.search(svg[:65536])
    if not m:
        return svg

    def repl(mo: re.Match) -> str:
        value = float(mo.group(3)) * _UNIT_PX[mo.group(4).lower()]
        q = mo.group(2)
        return f"{mo.group(1)}={q}{value:.4f}{q}"

    tag = _UNIT_ATTR.sub(repl, m.group(1))
    if tag == m.group(1):
        return svg
    return svg[: m.start()] + tag + svg[m.end():]


def _num(attrs: bytes, name: str) -> float | None:
    m = re.search(rb"\b" + name.encode() + rb"\s*=\s*[\"']?\s*([0-9]*\.?[0-9]+)", attrs, re.I)
    if not m:
        return None
    try:
        v = float(m.group(1))
    except ValueError:
        return None
    return v if v > 0 else None


def _aspect_ratio(svg: str) -> float:
    """Height/width ratio from viewBox or the root width/height attributes."""
    try:
        head = svg.encode("utf-8", errors="ignore")[:65536]
    except Exception:
        return 1.0
    m = _ROOT_TAG.search(head)
    attrs = m.group(1) if m else b""
    vb = re.search(rb"\bviewBox\s*=\s*[\"']\s*([-0-9.]+)[\s,]+([-0-9.]+)[\s,]+([-0-9.]+)[\s,]+([-0-9.]+)", attrs, re.I)
    if vb:
        try:
            vw, vh = float(vb.group(3)), float(vb.group(4))
            if vw > 0 and vh > 0:
                return min(1e6, max(1e-6, vh / vw))
        except ValueError:
            pass
    w, h = _num(attrs, "width"), _num(attrs, "height")
    if w and h:
        return min(1e6, max(1e-6, h / w))
    return 1.0


def _clamp_render(render: int, axis: str, ratio: float) -> int:
    """Largest render hint that keeps both edges and total pixels in budget."""
    edge, pixels = limits.MAX_RENDER_EDGE, limits.MAX_RENDER_PIXELS
    r = float(max(render, 1))
    if axis == "width":
        r = min(r, edge, edge / ratio, math.sqrt(pixels / ratio))
    else:
        r = min(r, edge, edge * ratio, math.sqrt(pixels * ratio))
    return max(1, int(r))


def _bound_image(im: Image.Image) -> Image.Image:
    """Last-resort guard if resvg ignored the size hint."""
    w, h = im.size
    if w <= 0 or h <= 0:
        raise DecodeError("resvg produced an empty image")
    scale = min(
        1.0,
        math.sqrt(limits.MAX_RENDER_PIXELS / (w * h)),
        limits.MAX_RENDER_EDGE / max(w, h),
    )
    if scale < 1.0:
        im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.Resampling.LANCZOS)
    return im


def decode(path: str, size: int) -> Image.Image:
    p = Path(path)
    raw = p.read_bytes()
    if raw.startswith(b"\x1f\x8b"):        # .svgz
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(raw)) as g:
                raw = g.read(limits.MAX_SVG_BYTES + 1)
        except Exception as exc:
            raise DecodeError(f"svgz decompression failed: {exc}") from exc
    if len(raw) > limits.MAX_SVG_BYTES:
        raise DecodeError(f"svg source too large ({len(raw)} bytes)")

    try:
        svg = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        svg = raw.decode("utf-8", errors="replace")
    svg = _normalize_root_units(svg)

    import resvg_py

    # Render at 2x the requested size so the final LANCZOS downscale stays crisp.
    render = max(size * 2, 64)
    ratio = _aspect_ratio(svg)
    last_exc: Exception | None = None

    # Both attempts carry an explicit, budget-clamped size; there is deliberately
    # no unconstrained "{}" fallback.
    for axis in ("width", "height"):
        hint = _clamp_render(render, axis, ratio)
        try:
            png = resvg_py.svg_to_bytes(svg_string=svg, **{axis: hint})
            if png:
                im = Image.open(io.BytesIO(png))
                im.load()
                return _bound_image(im).convert("RGBA")
        except Exception as exc:  # try the next constraint
            last_exc = exc
    raise DecodeError(f"resvg render failed: {last_exc}")
