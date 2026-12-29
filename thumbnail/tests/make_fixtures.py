"""Generate self-contained sample files for every supported format (no external assets)."""

from __future__ import annotations

import io
import struct
import zipfile
from pathlib import Path

from PIL import Image, ImageDraw


def _gradient(w: int, h: int) -> Image.Image:
    return Image.linear_gradient("L").resize((w, h)).convert("RGB")


def make_png(path: Path) -> None:
    # transparent background with opaque shapes -> exercises alpha preservation
    im = Image.new("RGBA", (1024, 768), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    d.rectangle([80, 80, 940, 690], fill=(240, 246, 252, 255), outline=(59, 130, 246, 255), width=12)
    d.ellipse([340, 200, 680, 540], fill=(37, 99, 235, 255))
    d.polygon([(512, 260), (620, 470), (404, 470)], fill=(250, 204, 21, 255))
    im.save(path, "PNG")


def make_jpg(path: Path) -> None:
    # 4000x3000 + EXIF orientation 6 (rotate 90 CW => displayed portrait)
    w, h = 4000, 3000
    bg = _gradient(w, h).convert("RGBA")
    d = ImageDraw.Draw(bg)
    d.rectangle([0, 0, w // 2, h], fill=(219, 234, 254, 255))
    d.ellipse([w // 2 - 600, h // 2 - 600, w // 2 + 600, h // 2 + 600], fill=(220, 38, 38, 255))
    d.rectangle([0, 0, w - 1, h - 1], outline=(17, 24, 39, 255), width=40)
    exif = Image.Exif()
    exif[0x0112] = 6
    bg.convert("RGB").save(path, "JPEG", quality=88, exif=exif)


def make_tiff(path: Path) -> None:
    frames = []
    for i, color in enumerate([(255, 99, 71), (60, 179, 113), (65, 105, 225)]):
        f = Image.new("RGB", (640, 480), color)
        d = ImageDraw.Draw(f)
        d.rectangle([40 + i * 40, 40 + i * 40, 300 + i * 40, 240 + i * 40], fill=(255, 255, 255))
        frames.append(f)
    frames[0].save(path, "TIFF", save_all=True, append_images=frames[1:], compression="tiff_deflate")


def make_svg(path: Path) -> None:
    svg = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" width="320" height="200" viewBox="0 0 320 200">
  <script type="text/javascript">throw new Error("svg scripts must not run");</script>
  <defs>
    <linearGradient id="g" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0" stop-color="#38bdf8"/><stop offset="1" stop-color="#6366f1"/>
    </linearGradient>
  </defs>
  <rect x="10" y="10" width="300" height="180" rx="24" fill="url(#g)" stroke="#1e293b" stroke-width="4"/>
  <circle cx="110" cy="100" r="46" fill="#fbbf24"/>
  <text x="200" y="112" font-size="34" font-family="sans-serif" text-anchor="middle" fill="#ffffff">SVG</text>
</svg>
"""
    path.write_text(svg, encoding="utf-8")


def make_dxf(path: Path) -> None:
    import ezdxf
    from ezdxf.enums import TextEntityAlignment

    doc = ezdxf.new("R2010")
    msp = doc.modelspace()
    msp.add_lwpolyline([(0, 0), (160, 0), (160, 100), (0, 100)], close=True)
    msp.add_circle((80, 50), 32)
    msp.add_line((0, 0), (160, 100))
    msp.add_line((0, 100), (160, 0))
    msp.add_text("DXF", dxfattribs={"height": 16}).set_placement((80, 120), align=TextEntityAlignment.MIDDLE_CENTER)
    doc.saveas(path)


def make_plt(path: Path) -> None:
    # raw HP-GL text WITHOUT the ESC%0B prefix (common output of CAM software)
    hpgl = (
        "IN;SP1;PU100,100;PD900,100;PD900,800;PD100,800;PD100,100;PU;"
        "PU300,300;PD700,300;PD700,600;PD300,600;PD300,300;PU;SP0;"
    )
    path.write_text(hpgl, encoding="ascii")


def _preview_png_bytes() -> bytes:
    im = Image.new("RGB", (400, 300), (247, 247, 247))
    d = ImageDraw.Draw(im)
    d.rectangle([20, 20, 380, 280], outline=(120, 60, 180), width=10)
    d.ellipse([140, 80, 260, 200], fill=(120, 60, 180))
    buf = io.BytesIO()
    im.save(buf, "PNG")
    return buf.getvalue()


def make_cdr_zip(path: Path) -> None:
    """Simulate a CorelDRAW X6+ package: zip with previews/thumbnail.png."""
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("mimetype", "application/x-coreldraw")
        zf.writestr("content/root.dat", b"fake coreldraw content")
        zf.writestr("previews/thumbnail.png", _preview_png_bytes())


def make_cdr_riff(path: Path) -> None:
    """Simulate a CorelDRAW <= X3 RIFF file with a DISP chunk holding a CF_DIB bitmap."""
    im = Image.new("RGB", (320, 240), (250, 240, 220))
    d = ImageDraw.Draw(im)
    d.rectangle([30, 30, 290, 210], fill=(30, 120, 180))
    d.rectangle([110, 70, 210, 170], fill=(250, 220, 60))
    buf = io.BytesIO()
    im.save(buf, "BMP")
    bmp = buf.getvalue()
    dib = bmp[14:]                           # strip BITMAPFILEHEADER
    payload = b"\x00\x00\x00\x00" + dib      # 4-byte CF_DIB clipboard format tag + BITMAPINFOHEADER
    chunk = b"DISP" + struct.pack("<I", len(payload)) + payload
    body = b"CDRX" + chunk
    path.write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def make_dst(path: Path) -> None:
    import math

    import pyembroidery

    pat = pyembroidery.EmbPattern()
    ST, JUMP, COLOR_CHANGE = pyembroidery.STITCH, pyembroidery.JUMP, pyembroidery.COLOR_CHANGE

    def polyline(points, step=20.0):
        """Add stitches densely along a polyline (realistic stitch lengths)."""
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            dist = math.hypot(x1 - x0, y1 - y0)
            n = max(1, int(dist // step))
            for i in range(n + 1):
                pat.add_stitch_absolute(ST, x0 + (x1 - x0) * i / n, y0 + (y1 - y0) * i / n)

    # frame (satin-like dense outline)
    polyline([(0, 0), (400, 0), (400, 300), (0, 300), (0, 0)])
    # diamond
    pat.add_stitch_absolute(JUMP, 200, 40)
    polyline([(200, 40), (360, 150), (200, 260), (40, 150), (200, 40)])
    # second colour: cross
    pat.add_stitch_absolute(COLOR_CHANGE, 120, 150)
    polyline([(120, 150), (280, 150)])
    pat.add_stitch_absolute(JUMP, 200, 80)
    polyline([(200, 80), (200, 220)])
    pat.end()
    pyembroidery.write_dst(pat, str(path))


def build(outdir: Path) -> dict[str, Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    makers = {
        "sample.png": make_png,
        "sample.jpg": make_jpg,
        "sample.tif": make_tiff,
        "sample.svg": make_svg,
        "sample.dxf": make_dxf,
        "sample.plt": make_plt,
        "sample.cdr": make_cdr_zip,
        "sample_riff.cdr": make_cdr_riff,
        "sample.dst": make_dst,
    }
    result: dict[str, Path] = {}
    for name, fn in makers.items():
        p = outdir / name
        fn(p)
        result[name] = p
    return result


if __name__ == "__main__":
    import sys

    out = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "fixtures"
    for name, p in build(out).items():
        print(f"{name:18s} {p.stat().st_size:>9,d} bytes  {p}")
