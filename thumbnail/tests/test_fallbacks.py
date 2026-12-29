"""Failure-path tests: broken inputs never raise, always yield a placeholder."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
from PIL import Image

from thumbtool import thumbnail
from thumbtool.cache import NEG_CACHE


@pytest.fixture(autouse=True)
def _clear_cache():
    NEG_CACHE.clear()
    yield
    NEG_CACHE.clear()


def _png_ok(res):
    assert res.status == "placeholder", res
    assert res.decoder == "placeholder"
    assert res.mime == "image/png"
    assert (res.width, res.height) == (256, 256)
    im = Image.open(io.BytesIO(res.data))
    im.load()
    assert im.format == "PNG"


def test_corrupt_png(tmp_path):
    p = tmp_path / "bad.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"garbage" * 10)
    res = thumbnail(str(p), size=256)
    _png_ok(res)
    assert res.error


def test_empty_file(tmp_path):
    p = tmp_path / "empty.png"
    p.write_bytes(b"")
    res = thumbnail(str(p), size=256)
    _png_ok(res)


def test_unknown_extension(tmp_path):
    p = tmp_path / "mystery.xyz"
    p.write_bytes(b"random binary data")
    res = thumbnail(str(p), size=256)
    _png_ok(res)
    assert "unsupported" in (res.error or "")


def test_oversize_gate(fixtures):
    res = thumbnail(str(fixtures["sample.png"]), size=256, max_bytes=16)
    _png_ok(res)
    assert "max_bytes" in (res.error or "")


def test_placeholder_format_jpg(fixtures, tmp_path):
    p = tmp_path / "nope.zzz"
    p.write_bytes(b"abc")
    res = thumbnail(str(p), size=96, fmt="jpg")
    assert res.status == "placeholder"
    assert res.mime == "image/jpeg"
    assert Image.open(io.BytesIO(res.data)).format == "JPEG"


def test_nonexistent_raises():
    with pytest.raises(FileNotFoundError):
        thumbnail(r"C:\definitely\not\here.png")


def test_directory_raises(tmp_path):
    with pytest.raises(IsADirectoryError):
        thumbnail(str(tmp_path))


def test_timeout_kills_worker(fixtures, monkeypatch):
    # test-only hanging worker: parent must kill the whole child process tree
    monkeypatch.setattr("thumbtool.pipeline._WORKER_MODULE", "tests.hang_worker")
    t0 = time.monotonic()
    res = thumbnail(str(fixtures["sample.dst"]), size=111, timeout=1.5)
    elapsed = time.monotonic() - t0
    assert res.status == "placeholder", res
    assert "exceed" in (res.error or "").lower() or "timeout" in (res.error or "").lower()
    assert elapsed < 6.0, f"call took {elapsed:.1f}s (timeout not enforced)"


def test_negative_cache(tmp_path):
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"\x89PNG\r\n\x1a\n" + b"garbage" * 10)
    r1 = thumbnail(str(bad), size=200)
    r2 = thumbnail(str(bad), size=200)
    assert r1.status == r2.status == "placeholder"
    assert "remembered failure" in (r2.error or "")


def test_concurrent_calls(fixtures):
    p = str(fixtures["sample.dxf"])

    def call(_):
        return thumbnail(p, size=128, isolate=False)

    with ThreadPoolExecutor(max_workers=8) as ex:
        results = list(ex.map(call, range(8)))
    assert all(r.status == "ok" for r in results)


def test_cli_json_and_exit_codes(fixtures, tmp_path):
    out = tmp_path / "cli_out.png"
    cmd = [sys.executable, "-m", "thumbtool.cli", str(fixtures["sample.dxf"]), "-o", str(out), "-s", "120", "--json"]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    meta = json.loads(proc.stdout.strip().splitlines()[-1])
    assert meta["status"] == "ok" and meta["width"] == 120 and out.exists()

    bad = tmp_path / "bad.bin"
    bad.write_bytes(b"\x00\x01\x02")
    out2 = tmp_path / "cli_bad.png"
    cmd2 = [sys.executable, "-m", "thumbtool.cli", str(bad), "-o", str(out2)]
    proc2 = subprocess.run(cmd2, capture_output=True, text=True, timeout=60)
    assert proc2.returncode == 2, proc2.stdout + proc2.stderr
    assert out2.exists()
