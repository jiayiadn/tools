"""Regression tests for the hardening fixes (input safety, budgets, alpha, cache)."""
from __future__ import annotations

import gzip
import io
import struct
import math
import threading
import time
import http.server
import socketserver
from pathlib import Path

import pytest
from PIL import Image

from thumbtool import detect, limits, placeholder, postprocess, thumbnail
from thumbtool.cache import NEG_CACHE
from thumbtool.cli import main as cli_main
from thumbtool.errors import public_error
from thumbtool import pipeline


@pytest.fixture(autouse=True)
def _clear_cache():
    NEG_CACHE.clear()
    yield
    NEG_CACHE.clear()


# ---------------- 尺寸 / 比例 / 质量 ----------------

def test_semitransparent_pixels_are_preserved():
    im = Image.new("RGBA", (4, 4), (255, 0, 0, 128))
    out = postprocess.fit_image(im, 8, "contain")
    assert out.getpixel((3, 3)) == (255, 0, 0, 128)
    assert out.getpixel((0, 0)) == (0, 0, 0, 0)


def test_contain_never_upscales():
    out = postprocess.fit_image(Image.new("RGBA", (8, 4), (0, 255, 0, 255)), 256, "contain")
    assert out.getchannel("A").getbbox() == (124, 126, 132, 130)


def test_cover_extreme_ratio_stays_filled():
    for wh in ((1, 10000), (10000, 1), (3, 7)):
        out = postprocess.fit_image(Image.new("RGBA", wh, (0, 0, 255, 255)), 256, "cover")
        assert out.size == (256, 256)
        assert out.getpixel((0, 0))[3] == 255


def test_placeholder_honours_small_size():
    for s in (16, 17, 31, 32):
        enc = placeholder.placeholder_bytes("png", s, "png")
        assert (enc.width, enc.height) == (s, s)
        assert Image.open(io.BytesIO(enc.data)).size == (s, s)


def test_quality_and_lossless_webp(fixtures):
    p = str(fixtures["sample.png"])
    assert thumbnail(p, size=96, fmt="jpg", quality=30).status == "ok"
    ll = thumbnail(p, size=96, fmt="webp", lossless_webp=True)
    assert ll.status == "ok" and ll.mime == "image/webp"


def test_pillow_global_pixel_limit_untouched(fixtures):
    before = Image.MAX_IMAGE_PIXELS
    import thumbtool.decoders.raster  # noqa: F401
    # raster import must not mutate Pillow's process-wide default (or assign 200M)
    assert Image.MAX_IMAGE_PIXELS == before
    assert Image.MAX_IMAGE_PIXELS < 200_000_000


# ---------------- 探测 / 输入校验 ----------------

def test_detect_rejects_unknown_extension_even_with_svg_content(tmp_path):
    p = tmp_path / "note.txt"
    p.write_bytes(b'<svg xmlns="http://www.w3.org/2000/svg" width="10" height="10"/>')
    assert detect.detect(str(p)) is None
    assert thumbnail(str(p), size=64).status == "placeholder"


@pytest.mark.parametrize("name,data", [
    ("blob.bin", b"PU123,4;PD567,8;"),
    ("doc.pdf", b"0\r\nSECTION\r\n2\r\nHEADER\r\n"),
    ("x.xyz", b"RIFF\x00\x00\x00\x00CDR9abcd"),
])
def test_detect_weak_signatures_cannot_steer_unknown_extensions(tmp_path, name, data):
    p = tmp_path / name
    p.write_bytes(data)
    assert detect.detect(str(p)) is None


def test_strict_parameter_validation(fixtures):
    p = str(fixtures["sample.png"])
    for kw in (
        {"timeout": float("nan")}, {"timeout": float("inf")},
        {"max_bytes": -1}, {"max_bytes": 0}, {"size": True},
        {"quality": 0}, {"quality": 101}, {"fmt": 7}, {"fit": 7},
    ):
        with pytest.raises(ValueError):
            thumbnail(p, **kw)


def test_out_of_range_size_is_clamped_with_warning(fixtures):
    with pytest.warns(UserWarning):
        r = thumbnail(str(fixtures["sample.png"]), size=99999)
    assert r.width == limits.MAX_SIZE


def test_svgz_is_supported(tmp_path):
    svg = b'<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20"><rect width="20" height="20" fill="red"/></svg>'
    p = tmp_path / "a.svgz"
    p.write_bytes(gzip.compress(svg))
    assert detect.detect(str(p)) == "svg"
    r = thumbnail(str(p), size=64, timeout=8)
    assert r.status == "ok", r.error
    assert (r.width, r.height) == (64, 64)


def test_svg_physical_units_are_normalised(tmp_path):
    # Real CAD/pattern exports use mm on the root svg; resvg rejects those.
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" width="50.377mm" height="150.368mm" '
        'viewBox="0 0 50.377 150.368"><rect width="50" height="150" fill="red"/></svg>'
    )
    p = tmp_path / "mm.svg"
    p.write_text(svg, encoding="utf-8")
    r = thumbnail(str(p), size=128, timeout=8)
    assert r.status == "ok", r.error
    assert (r.width, r.height) == (128, 128)


def test_extreme_svg_aspect_ratio_is_pixel_bounded(tmp_path):
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 10000" width="1" height="10000">'
        '<rect width="1" height="10000" fill="red"/></svg>'
    )
    p = tmp_path / "tall.svg"
    p.write_text(svg, encoding="utf-8")
    r = thumbnail(str(p), size=256, timeout=8)
    assert r.status == "ok", r.error
    assert (r.width, r.height) == (256, 256)


# ---------------- 真实样本暴露的格式兼容 ----------------

def _make_5ch_tiff(path: Path, w: int = 4, h: int = 2) -> None:
    """Uncompressed CMYK+alpha TIFF (Pillow's OPEN_INFO has no 5-channel key)."""
    pixels = bytes((0, 0, 0, 0, 255)) * (w * h)
    bits_off = 8 + len(pixels)
    ifd_off = bits_off + 10
    entries = [
        (0x0100, 4, 1, w), (0x0101, 4, 1, h), (0x0102, 3, 5, bits_off),
        (0x0103, 3, 1, 1), (0x0106, 3, 1, 5), (0x0111, 4, 1, 8),
        (0x0115, 3, 1, 5), (0x0116, 4, 1, h), (0x0117, 4, 1, len(pixels)),
        (0x0152, 3, 1, 2),
    ]
    buf = bytearray(b"II*\x00" + struct.pack("<I", ifd_off) + pixels + struct.pack("<5H", *([8] * 5)))
    buf += struct.pack("<H", len(entries))
    for tag, typ, cnt, val in entries:
        buf += struct.pack("<HHI", tag, typ, cnt)
        buf += struct.pack("<I", val) if typ == 4 else struct.pack("<HH", val, 0)
    buf += struct.pack("<I", 0)
    path.write_bytes(bytes(buf))


def test_cmyk_alpha_tiff_compat(tmp_path):
    p = tmp_path / "5ch.tif"
    _make_5ch_tiff(p)
    from PIL import Image as _I
    with pytest.raises(Exception):
        _I.open(p).load()          # Pillow alone rejects this file
    r = thumbnail(str(p), size=64, timeout=8)
    assert r.status == "ok", r.error
    assert r.decoder == "tiff"


def test_legacy_hpgl_text_is_drawn(tmp_path):
    p = tmp_path / "legacy.plt"
    p.write_bytes(
        b"IN;\r\nVS32,1;\r\nSP1;\r\n"
        b"PU0 0;\r\nPD100 0;\r\nPD100 100;\r\nPD0 100;\r\nPD0 0;\r\nPU;"
    )
    r = thumbnail(str(p), size=128, timeout=8)
    assert r.status == "ok", r.error
    assert r.decoder == "plt"


# ---------------- URL 安全 ----------------

@pytest.mark.parametrize("url", [
    "http://127.0.0.1/x.png",
    "http://localhost/x.png",
    "http://169.254.169.254/latest/meta-data/",
    "http://10.0.0.5:80/x.png",
    "http://[::1]/x.png",
    "ftp://example.com/x.png",
    "http://user:pass@example.com/x.png",
    "http://example.com:8080/x.png",
])
def test_unsafe_urls_rejected_by_preflight(url):
    from thumbtool.errors import UnsafeURLError
    with pytest.raises(UnsafeURLError):
        pipeline._assert_url_safe(url)


def test_public_url_passes_preflight():
    pipeline._assert_url_safe("https://s3.cn-north-1.amazonaws.com.cn/a.cdr")


def test_url_error_is_sanitised(monkeypatch):
    def boom(url, max_bytes, timeout, deadline):
        raise RuntimeError("failed at C:\\Users\\secret\\AppData\\Local\\Temp\\thumbtool_url_abcd.png")
    monkeypatch.setattr(pipeline, "_fetch_url", boom)
    r = thumbnail("https://example.com/x.png", size=64)
    assert r.status == "placeholder"
    assert "secret" not in (r.error or "")
    assert "<path>" in (r.error or "")


def test_public_error_masks_url_credentials():
    assert "hunter2" not in public_error("download failed: https://user:hunter2@example.com/x")


def test_download_budget_bounds_slow_drip(monkeypatch):
    monkeypatch.setattr(pipeline, "_assert_url_safe", lambda url: None)
    png = io.BytesIO()
    Image.new("RGB", (32, 32), (1, 2, 3)).save(png, "PNG")
    data = png.getvalue()

    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            for _ in range(30):
                try:
                    self.wfile.write(data[:16])
                    self.wfile.flush()
                    time.sleep(0.2)
                except Exception:
                    return

    srv = socketserver.TCPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        url = "http://127.0.0.1:%d/x.png" % srv.server_address[1]
        t0 = time.monotonic()
        with pytest.raises((pipeline._Timeout, OSError)):
            pipeline._fetch_url(url, 10**6, 0.5, time.monotonic() + 0.5)
        assert time.monotonic() - t0 < 2.0
    finally:
        srv.shutdown()


# ---------------- 负缓存 / 隔离 / CLI ----------------

def test_timeout_is_not_remembered(tmp_path):
    p = tmp_path / "a.png"
    Image.new("RGB", (16, 8), (1, 2, 3)).save(p)
    monkeypatch_target = "thumbtool.pipeline._WORKER_MODULE"
    import pytest as _pt
    with _pt.MonkeyPatch.context() as mp:
        mp.setattr(monkeypatch_target, "tests.hang_worker")
        r1 = thumbnail(str(p), size=64, timeout=0.4, isolate=True)
        assert r1.status == "placeholder"
    r2 = thumbnail(str(p), size=64, timeout=0.4, isolate=True)
    assert "remembered failure" not in (r2.error or "")


def test_neg_cache_key_includes_timeout(tmp_path):
    p = tmp_path / "bad.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"x" * 10)
    r1 = thumbnail(str(p), size=64, timeout=2)
    assert r1.status == "placeholder"
    r2 = thumbnail(str(p), size=64, timeout=9)
    assert "remembered failure" not in (r2.error or "")


def test_cli_refuses_to_overwrite_source(tmp_path):
    src = tmp_path / "a.png"
    Image.new("RGB", (20, 10), (255, 0, 0)).save(src)
    before = src.read_bytes()
    assert cli_main([str(src), "-o", str(src), "-s", "64"]) == 1
    assert src.read_bytes() == before


# ---------------- 队列与内存护栏 ----------------

def test_queue_caps_concurrency_at_ten(fixtures, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    lock = threading.Lock()
    cur = 0
    peak = 0

    def slow(kind, path, size, timeout):
        nonlocal cur, peak
        with lock:
            cur += 1
            peak = max(peak, cur)
        try:
            time.sleep(0.15)
            return Image.new("RGBA", (16, 16), (1, 2, 3, 255))
        finally:
            with lock:
                cur -= 1

    monkeypatch.setattr(pipeline, "_decode_isolated", slow)
    p = str(fixtures["sample.svg"])
    with ThreadPoolExecutor(max_workers=25) as ex:
        futs = [ex.submit(thumbnail, p, size=64, isolate=True, queue_timeout=10) for _ in range(25)]
        results = [f.result() for f in futs]
    assert all(r.status == "ok" for r in results)
    assert peak == 10                       # saturates 10 slots, never exceeds them
    assert pipeline.queue_stats() == {"active": 0, "queued": 0, "limit": limits.CONCURRENCY}


def test_queue_timeout_is_bounded_and_not_cached(fixtures, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    release = threading.Event()

    def block(kind, path, size, timeout):
        release.wait(10)
        return Image.new("RGBA", (16, 16), (1, 2, 3, 255))

    monkeypatch.setattr(pipeline, "_decode_isolated", block)
    p = str(fixtures["sample.svg"])
    with ThreadPoolExecutor(max_workers=limits.CONCURRENCY + 1) as ex:
        futs = [
            ex.submit(thumbnail, p, size=64, isolate=True, timeout=10)
            for _ in range(limits.CONCURRENCY)
        ]
        try:
            deadline = time.monotonic() + 5
            while pipeline.queue_stats()["active"] < limits.CONCURRENCY and time.monotonic() < deadline:
                time.sleep(0.02)
            assert pipeline.queue_stats()["active"] == limits.CONCURRENCY
            assert pipeline.queue_stats()["queued"] == 0
            t0 = time.monotonic()
            r = thumbnail(p, size=64, isolate=True, queue_timeout=0.4)
            assert time.monotonic() - t0 < 2.0
            assert r.status == "placeholder"
            assert "queue timeout" in (r.error or "")
        finally:
            release.set()
        for f in futs:
            assert f.result().status == "ok"
    # 队列超时未被写入负缓存：释放后重试应成功
    r2 = thumbnail(p, size=64, isolate=True, timeout=10, queue_timeout=5)
    assert r2.status == "ok" and "remembered failure" not in (r2.error or "")


def test_large_raster_routes_to_subprocess(tmp_path, monkeypatch):
    p_big = tmp_path / "big.png"
    Image.new("RGB", (200, 100), (5, 5, 5)).save(p_big)
    p_small = tmp_path / "small.png"
    Image.new("RGB", (20, 20), (5, 5, 5)).save(p_small)
    calls = []
    monkeypatch.setattr(limits, "INPROC_PIXEL_LIMIT", 1000)

    def fake_iso(kind, path, size, timeout):
        calls.append(("iso", kind))
        return Image.new("RGBA", (size, size), (9, 9, 9, 255))

    def fake_in(kind, path, size):
        calls.append(("in", kind))
        return Image.new("RGBA", (size, size), (9, 9, 9, 255))

    monkeypatch.setattr(pipeline, "_decode_isolated", fake_iso)
    monkeypatch.setattr(pipeline, "_decode_inproc", fake_in)
    assert thumbnail(str(p_big), size=64).status == "ok"
    assert thumbnail(str(p_small), size=64).status == "ok"
    assert ("iso", "png") in calls and ("in", "png") in calls


def test_memory_pressure_blocks_until_queue_timeout(fixtures, monkeypatch):
    monkeypatch.setattr(pipeline, "_memory_ok", lambda: False)
    p = str(fixtures["sample.png"])
    t0 = time.monotonic()
    r = thumbnail(p, size=64, queue_timeout=0.4)
    assert time.monotonic() - t0 < 2.0
    assert r.status == "placeholder" and "queue timeout" in (r.error or "")
    assert pipeline.queue_stats()["active"] == 0


def test_fifo_gate_is_strictly_fifo_and_bounded():
    g = pipeline._FifoGate(1)
    assert g.acquire(1.0)
    order = []
    lock = threading.Lock()
    done = threading.Event()

    def worker(i):
        assert g.acquire(5.0)
        with lock:
            order.append(i)
        g.release()
        if len(order) == 4:
            done.set()

    threads = []
    for i in range(4):
        t = threading.Thread(target=worker, args=(i,))
        t.start()
        threads.append(t)
        time.sleep(0.05)        # deterministic enqueue order 0,1,2,3
    assert not done.is_set()    # gate still held by main thread
    g.release()
    assert done.wait(5.0)
    for t in threads:
        t.join(2.0)
    assert order == [0, 1, 2, 3]
    assert g.stats() == (0, 0)


def test_worker_has_no_env_test_hook():
    import inspect
    import thumbtool.worker as w
    assert "THUMBTOOL_TEST_HANG" not in inspect.getsource(w)
