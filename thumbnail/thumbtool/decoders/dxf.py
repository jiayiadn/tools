"""DXF decoder via ezdxf addons.drawing (matplotlib Agg backend, headless)."""

from __future__ import annotations

import os
import tempfile

from PIL import Image

from ..errors import DecodeError


def _render(layout, out_path: str) -> None:
    from ezdxf.addons.drawing import matplotlib as mplbe

    mplbe.qsave(layout, out_path, bg="#FFFFFF", dpi=96)


def decode(path: str, size: int) -> Image.Image:
    import matplotlib

    matplotlib.use("Agg", force=True)
    import ezdxf
    from matplotlib import pyplot as plt

    doc = None
    auditor = None
    try:
        doc, auditor = ezdxf.recover.readfile(path)
    except Exception:
        try:
            doc = ezdxf.readfile(path)
        except Exception as exc:
            raise DecodeError(f"ezdxf cannot read dxf: {exc}") from exc

    msp = doc.modelspace()
    layouts = [msp]
    # paperspace layouts as fallback when modelspace is empty
    try:
        for layout in doc.layouts:
            if layout.name.lower() != "model":
                layouts.append(layout)
    except Exception:
        pass

    last_exc: Exception | None = None
    with tempfile.TemporaryDirectory(prefix="thumbtool_dxf_") as td:
        out = os.path.join(td, "dxf.png")
        for layout in layouts:
            try:
                if len(layout) == 0:
                    continue
            except Exception:
                continue
            try:
                _render(layout, out)
                im = Image.open(out)
                im.load()
                if im.width > 0 and im.height > 0:
                    return im.convert("RGBA")
            except Exception as exc:
                last_exc = exc
            finally:
                try:
                    plt.close("all")
                except Exception:
                    pass
                if os.path.exists(out):
                    try:
                        os.remove(out)
                    except OSError:
                        pass

    raise DecodeError(f"dxf render failed: {last_exc or 'empty drawing'}")