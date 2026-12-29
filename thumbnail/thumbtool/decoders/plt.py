"""HP-GL / HP-GL2 (.plt) decoder via ezdxf's hpgl2 add-on.

ezdxf's hpgl2 parser expects the HP-GL/2 mode escape sequence; raw plotter
files exported by CAM software often omit it, so a missing prefix is added
before parsing. If the pixel export fails, the SVG export is rendered with resvg.
"""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from ..errors import DecodeError

_ESC_HPGL2 = b"\x1b%0B"


def decode(path: str, size: int) -> Image.Image:
    data = Path(path).read_bytes()
    if not data:
        raise DecodeError("empty plt file")
    if not data.startswith(b"\x1b%"):
        data = _ESC_HPGL2 + data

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
    except Exception as exc:
        raise DecodeError(f"hpgl render failed: {exc}") from exc

    raise DecodeError("hpgl produced no image (not HP-GL/2 data?)")