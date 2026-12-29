"""SVG decoder via resvg (resvg-py binding).

resvg parses and rasterizes the document without executing scripts and without
fetching external resources, so untrusted SVG input is safe to render here.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from .. import limits
from ..errors import DecodeError


def decode(path: str, size: int) -> Image.Image:
    p = Path(path)
    raw = p.read_bytes()
    if len(raw) > limits.MAX_SVG_BYTES:
        raise DecodeError(f"svg source too large ({len(raw)} bytes)")

    try:
        svg = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        svg = raw.decode("utf-8", errors="replace")

    import resvg_py

    # Render at 2x the requested size so the final LANCZOS downscale stays crisp.
    render = max(size * 2, 64)
    last_exc: Exception | None = None

    for kwargs in ({"width": render}, {"height": render}, {}):
        try:
            png = resvg_py.svg_to_bytes(svg_string=svg, **kwargs)
            if png:
                im = Image.open(io.BytesIO(png))
                im.load()
                return im.convert("RGBA")
        except Exception as exc:  # try the next constraint
            last_exc = exc
    raise DecodeError(f"resvg render failed: {last_exc}")