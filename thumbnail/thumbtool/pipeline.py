"""Pipeline: resolve input -> detect -> (cache) -> decode (isolated) -> post-process.

Mirrors the layered flow of SageThumbs 2K's GetThumbnail:
  pre-checks -> limited read -> embedded preview / tiered decode -> resize -> output,
with a per-call wall-clock budget and a hard fallback to a placeholder image.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from pathlib import Path

from PIL import Image

from . import decoders, detect, limits, placeholder, postprocess
from .cache import NEG_CACHE
from .errors import DecodeError, UnsupportedFormatError

SEMAPHORE = threading.BoundedSemaphore(limits.CONCURRENCY)

_PKG_ROOT = str(Path(__file__).resolve().parent.parent)

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


class _InputTooLarge(Exception):
    pass


class _Timeout(Exception):
    pass


def _remaining(deadline: float) -> float:
    return deadline - time.monotonic()


def _fetch_url(url: str, max_bytes: int, timeout: float) -> str:
    """Download *url* into a temp file (keeps the URL's suffix for detection); caller deletes it."""
    suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
    if len(suffix) > 10 or not suffix.replace(".", "").isalnum():
        suffix = ""
    req = urllib.request.Request(url, headers={"User-Agent": "thumbtool/1.0"})
    fd, tmp = tempfile.mkstemp(prefix="thumbtool_url_", suffix=suffix)
    total = 0
    try:
        with os.fdopen(fd, "wb") as out, urllib.request.urlopen(req, timeout=timeout) as resp:
            while True:
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise _InputTooLarge(f"download exceeds max_bytes ({max_bytes})")
                out.write(chunk)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    return tmp


def _decode_inproc(kind: str, path: str, size: int) -> Image.Image:
    fn = decoders.resolve(kind)
    return fn(path, size)


def _decode_isolated(kind: str, path: str, size: int, timeout: float) -> Image.Image:
    if timeout <= 0:
        raise _Timeout("time budget exhausted before starting decoder")
    with tempfile.TemporaryDirectory(prefix="thumbtool_") as td:
        out = os.path.join(td, "out.png")
        cmd = [
            sys.executable,
            "-m",
            "thumbtool.worker",
            "--kind",
            kind,
            "--in",
            path,
            "--out",
            out,
            "--size",
            str(size),
        ]
        env = os.environ.copy()
        env["PYTHONPATH"] = _PKG_ROOT + os.pathsep + env.get("PYTHONPATH", "")
        try:
            proc = subprocess.run(
                cmd,
                timeout=timeout,
                capture_output=True,
                env=env,
                creationflags=_CREATE_NO_WINDOW,
            )
        except subprocess.TimeoutExpired as exc:
            raise _Timeout(f"decoder '{kind}' exceeded {timeout:.1f}s budget") from exc
        if proc.returncode != 0 or not os.path.exists(out):
            err = (proc.stderr or b"").decode("utf-8", errors="replace").strip()
            raise DecodeError(err.splitlines()[-1] if err else f"worker exited {proc.returncode}")
        im = Image.open(out)
        im.load()
        return im.convert("RGBA")


def thumbnail(
    src: str,
    *,
    size: int = limits.DEFAULT_SIZE,
    fit: str = "contain",
    fmt: str = "png",
    max_bytes: int = limits.MAX_BYTES,
    timeout: float = limits.DEFAULT_TIMEOUT,
    isolate: bool | None = None,
):
    """Generate a thumbnail for a local path or http(s) URL.

    Always returns a ThumbResult; decoding failures yield status="placeholder".
    Raises FileNotFoundError for a non-existent local path (caller error).
    """
    from .api import ThumbResult

    size = placeholder.normalize_size(size)
    fit = (fit or "contain").lower()
    if fit not in limits.VALID_FITS:
        raise ValueError(f"fit must be one of {limits.VALID_FITS}")
    fmt = (fmt or "png").lower()
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in ("png", "jpg", "webp"):
        raise ValueError("fmt must be png, jpg or webp")

    deadline = time.monotonic() + max(float(timeout), 0.1)
    tmp_download: str | None = None
    path: str

    is_url = isinstance(src, str) and src.lower().startswith(("http://", "https://"))
    if is_url:
        try:
            tmp_download = _fetch_url(src, max_bytes, min(limits.URL_TIMEOUT, max(timeout, 1.0)))
            path = tmp_download
        except _InputTooLarge as exc:
            enc = placeholder.placeholder_bytes("url", size, fmt)
            return ThumbResult(enc.data, enc.mime, enc.width, enc.height, "placeholder", "placeholder", str(exc))
        except Exception as exc:
            enc = placeholder.placeholder_bytes("url", size, fmt)
            return ThumbResult(enc.data, enc.mime, enc.width, enc.height, "placeholder", "placeholder", f"download failed: {exc}")
    else:
        path = os.fspath(src)
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        if os.path.isdir(path):
            raise IsADirectoryError(path)

    try:
        ext = Path(path).suffix.lower().lstrip(".")
        try:
            st = os.stat(path)
        except OSError as exc:
            enc = placeholder.placeholder_bytes(ext, size, fmt)
            return ThumbResult(enc.data, enc.mime, enc.width, enc.height, "placeholder", "placeholder", str(exc))

        # ① size gate (SageThumbs MaxSize)
        if st.st_size > max_bytes:
            enc = placeholder.placeholder_bytes(ext, size, fmt)
            return ThumbResult(
                enc.data, enc.mime, enc.width, enc.height, "placeholder", "placeholder",
                f"file exceeds max_bytes ({st.st_size} > {max_bytes})",
            )

        # ② detect
        kind = detect.detect(path)
        if kind is None:
            enc = placeholder.placeholder_bytes(ext, size, fmt)
            return ThumbResult(enc.data, enc.mime, enc.width, enc.height, "placeholder", "placeholder", "unsupported format")

        # ③ negative cache ("remembered failure")
        key = (os.path.abspath(path), st.st_mtime_ns, st.st_size, size, fit, fmt)
        remembered = NEG_CACHE.hit(key)
        if remembered is not None:
            enc = placeholder.placeholder_bytes(ext, size, fmt)
            return ThumbResult(enc.data, enc.mime, enc.width, enc.height, "placeholder", "placeholder", f"remembered failure: {remembered}")

        # ④ decode + ⑤ post-process (inside the admission semaphore)
        try:
            use_iso = decoders.should_isolate(kind) if isolate is None else bool(isolate)
            decoder_name = kind
            with SEMAPHORE:
                if use_iso:
                    img = _decode_isolated(kind, path, size, _remaining(deadline))
                else:
                    img = _decode_inproc(kind, path, size)
                enc = postprocess.finalize(img, size=size, fit=fit, fmt=fmt)
            return ThumbResult(enc.data, enc.mime, enc.width, enc.height, "ok", decoder_name, None)
        except Exception as exc:  # noqa: BLE001
            msg = f"{type(exc).__name__}: {exc}"
            NEG_CACHE.put(key, msg)
            enc = placeholder.placeholder_bytes(ext, size, fmt)
            return ThumbResult(enc.data, enc.mime, enc.width, enc.height, "placeholder", "placeholder", msg)
    finally:
        if tmp_download:
            try:
                os.remove(tmp_download)
            except OSError:
                pass