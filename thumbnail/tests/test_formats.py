"""Happy-path tests: every supported format yields a real thumbnail."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from thumbtool import thumbnail
from thumbtool import detect

CASES = [
    ("sample.png", "png", "png"),
    ("sample.jpg", "jpeg", "jpeg"),
    ("sample.tif", "tiff", "tiff"),
    ("sample.svg", "svg", "svg"),
    ("sample.dxf", "dxf", "dxf"),
    ("sample.plt", "plt", "plt"),
    ("sample.cdr", "cdr", "cdr"),
    ("sample_riff.cdr", "cdr", "cdr"),
    ("sample.dst", "dst", "dst"),
]


def _decode(res):
    im = Image.open(io.BytesIO(res.data))
    im.load()
    return im


@pytest.mark.parametrize("filename,expected_kind,expected_decoder", CASES)
def test_format_produces_thumbnail(fixtures, outdir, filename, expected_kind, expected_decoder):
    path = fixtures[filename]
    assert detect.detect(path) == expected_kind

    res = thumbnail(str(path), size=256)
    assert res.status == "ok", f"{filename}: {res.error}"
    assert res.decoder == expected_decoder
    assert res.mime == "image/png"
    assert (res.width, res.height) == (256, 256)

    im = _decode(res)
    assert im.size == (256, 256)
    assert im.mode == "RGBA"

    # the thumbnail must not be an empty / fully transparent canvas
    alpha = im.getchannel("A")
    assert alpha.getbbox() is not None, f"{filename}: empty thumbnail"

    # keep a copy for eyeballing
    (outdir / (Path(filename).stem + ".thumb.png")).write_bytes(res.data)


def test_png_alpha_preserved(fixtures):
    res = thumbnail(str(fixtures["sample.png"]), size=256)
    im = _decode(res)
    a = im.getchannel("A")
    lo, hi = a.getextrema()
    assert lo == 0 and hi == 255          # transparent background kept, shape opaque


def test_jpg_exif_orientation(fixtures):
    # EXIF orientation 6 on a 4000x3000 landscape -> displayed as 3000x4000 portrait
    res = thumbnail(str(fixtures["sample.jpg"]), size=256)
    im = _decode(res)
    bbox = im.getchannel("A").getbbox()
    assert bbox is not None
    bw, bh = bbox[2] - bbox[0], bbox[3] - bbox[1]
    assert bh > bw, f"expected portrait content after EXIF transpose, got {bw}x{bh}"
    assert bh == 256 and bw == 192


def test_tiff_uses_first_page(fixtures):
    res = thumbnail(str(fixtures["sample.tif"]), size=256)
    im = _decode(res).convert("RGB")
    # 640x480 -> 256x192, centered vertically (y offset 32).
    # Page-1 top-left corner (10,10) maps to canvas (4, 36) = tomato red (255,99,71).
    r, g, b = im.getpixel((6, 36))
    assert r > 180 and g < 160 and b < 140, (r, g, b)


def test_fit_cover_and_size(fixtures):
    res = thumbnail(str(fixtures["sample.png"]), size=128, fit="cover")
    assert res.status == "ok"
    assert (res.width, res.height) == (128, 128)
    # cover fills the canvas: no transparent border on the sides
    im = _decode(res)
    assert im.getpixel((0, 64))[3] == 255


def test_output_formats(fixtures):
    p = str(fixtures["sample.png"])
    jpg = thumbnail(p, size=96, fmt="jpg")
    assert jpg.status == "ok" and jpg.mime == "image/jpeg"
    assert Image.open(io.BytesIO(jpg.data)).format == "JPEG"

    webp = thumbnail(p, size=96, fmt="webp")
    assert webp.status == "ok" and webp.mime == "image/webp"
    assert Image.open(io.BytesIO(webp.data)).format == "WEBP"


def test_inproc_and_isolated_agree(fixtures):
    for name in ("sample.svg", "sample.dxf", "sample.plt", "sample.cdr", "sample.dst"):
        p = str(fixtures[name])
        a = thumbnail(p, size=128, isolate=True)
        b = thumbnail(p, size=128, isolate=False)
        assert a.status == b.status == "ok", f"{name}: {a.error} / {b.error}"
        assert a.width == b.width == 128


def test_svg_script_not_executed(fixtures):
    # the fixture SVG contains a <script> that throws if executed; rendering must still succeed
    res = thumbnail(str(fixtures["sample.svg"]), size=128)
    assert res.status == "ok"
