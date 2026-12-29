"""Pipeline: resolve input -> detect -> (cache) -> decode (isolated) -> post-process.

Mirrors the layered flow of SageThumbs 2K's GetThumbnail:
  pre-checks -> limited read -> embedded preview / tiered decode -> resize -> output,
with a per-call wall-clock budget and a hard fallback to a placeholder image.
"""
from __future__ import annotations

import ctypes
from collections import deque
import ipaddress
import logging
import math
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import warnings
from pathlib import Path

from PIL import Image

from . import decoders, detect, limits, placeholder, postprocess
from .cache import NEG_CACHE
from .errors import DecodeError, UnsafeURLError, UnsupportedFormatError, public_error

logger = logging.getLogger("thumbtool")

class _FifoGate:
    """Strict FIFO admission queue.

    Unlike a plain BoundedSemaphore, waiters are served in arrival order and
    can be cancelled cleanly on timeout without stealing a slot or leaking it.
    """

    def __init__(self, limit: int):
        self._limit = limit
        self._cond = threading.Condition()
        self._queue: "deque[object]" = deque()
        self._active = 0

    def acquire(self, timeout: float) -> bool:
        token = object()
        deadline = time.monotonic() + max(timeout, 0.0)
        with self._cond:
            self._queue.append(token)
            try:
                while True:
                    if self._queue and self._queue[0] is token and self._active < self._limit:
                        self._queue.popleft()
                        self._active += 1
                        return True
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        self._discard_locked(token)
                        return False
                    self._cond.wait(timeout=rem)
            except BaseException:
                self._discard_locked(token)
                raise

    def _discard_locked(self, token: object) -> None:
        try:
            self._queue.remove(token)
        except ValueError:
            pass
        self._cond.notify_all()

    def release(self) -> None:
        with self._cond:
            self._active = max(0, self._active - 1)
            self._cond.notify_all()

    def stats(self) -> tuple[int, int]:
        """(active jobs, queued waiters)."""
        with self._cond:
            return self._active, len(self._queue)


GATE = _FifoGate(limits.CONCURRENCY)     # admission queue for the whole job
_INPROC_SEM = threading.BoundedSemaphore(limits.INPROC_SLOTS)  # extra cap for in-process decodes


def queue_stats() -> dict[str, int]:
    """Expose queue state for monitoring: active, queued, limit."""
    active, queued = GATE.stats()
    return {"active": active, "queued": queued, "limit": limits.CONCURRENCY}


def _memory_available_bytes() -> int | None:
    """Best-effort free physical RAM; None if unavailable."""
    try:
        if os.name == "nt":
            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            m = _MemStatus()
            m.dwLength = ctypes.sizeof(_MemStatus)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return int(m.ullAvailPhys)
            return None
        if os.path.exists("/proc/meminfo"):
            with open("/proc/meminfo", "r", encoding="ascii") as f:
                for line in f:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) * 1024
    except Exception:
        return None
    return None


def _memory_ok() -> bool:
    avail = _memory_available_bytes()
    return avail is None or avail >= limits.MIN_AVAILABLE_MEMORY


def _should_use_isolated(kind: str, path: str, isolate: bool | None) -> bool:
    if isolate is not None:
        return bool(isolate)
    if decoders.should_isolate(kind):
        return True
    # Rasters default to in-process, but large ones are decoded in a subprocess
    # so a multi-hundred-MB pixel buffer cannot push the host process over OOM.
    try:
        if os.stat(path).st_size > limits.INPROC_MAX_FILE_BYTES:
            return True
    except OSError:
        return True
    try:
        with Image.open(path) as im:
            w, h = im.size
        return w * h > limits.INPROC_PIXEL_LIMIT
    except Exception:
        return True

_PKG_ROOT = str(Path(__file__).resolve().parent.parent)
_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_WORKER_MODULE = "thumbtool.worker"       # tests may point this at a hanging worker

# Only explicitly needed variables are passed to worker processes: no credentials,
# no inherited PYTHONPATH, no arbitrary environment-controlled behaviour.
_ENV_ALLOWLIST = (
    "PATH", "PATHEXT", "SYSTEMROOT", "WINDIR", "COMSPEC",
    "TEMP", "TMP", "APPDATA", "LOCALAPPDATA", "USERPROFILE",
    "HOMEDRIVE", "HOMEPATH", "HOME", "NUMBER_OF_PROCESSORS",
    "PROCESSOR_ARCHITECTURE", "PYTHONIOENCODING", "PYTHONUTF8",
    "MPLCONFIGDIR",
)


class _InputTooLarge(Exception):
    pass


class _Timeout(Exception):
    pass


def _remaining(deadline: float) -> float:
    return deadline - time.monotonic()


def _check_deadline(deadline: float, where: str) -> None:
    if _remaining(deadline) <= 0:
        raise _Timeout(f"time budget exhausted {where}")


# --------------------------------------------------------------------------- #
# URL preflight (SSRF)
# --------------------------------------------------------------------------- #

def _host_matches(host: str, pattern: str) -> bool:
    host = host.lower().rstrip(".")
    pattern = pattern.lower().rstrip(".")
    if pattern.startswith("*."):
        return host == pattern[2:] or host.endswith("." + pattern[2:])
    return host == pattern


def _assert_url_safe(url: str) -> None:
    parts = urllib.parse.urlsplit(url)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https"):
        raise UnsafeURLError("only http(s) URLs are supported")
    if parts.username or parts.password:
        raise UnsafeURLError("credentials embedded in URL are not allowed")
    host = parts.hostname
    if not host:
        raise UnsafeURLError("URL has no host")
    try:
        port = parts.port or (443 if scheme == "https" else 80)
    except ValueError as exc:
        raise UnsafeURLError("URL has an invalid port") from exc
    if port not in limits.URL_ALLOWED_PORTS:
        raise UnsafeURLError(f"port {port} is not allowed")
    allow = limits.URL_HOST_ALLOWLIST
    if allow and not any(_host_matches(host, p) for p in allow):
        raise UnsafeURLError("host is not in the URL allowlist")

    try:
        ips = [ipaddress.ip_address(host)]
    except ValueError:
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as exc:
            raise UnsafeURLError("host could not be resolved") from exc
        ips = []
        for info in infos:
            try:
                ips.append(ipaddress.ip_address(info[4][0]))
            except ValueError:
                continue
    if not ips:
        raise UnsafeURLError("host could not be resolved")
    for ip in ips:
        if (
            ip.is_private or ip.is_loopback or ip.is_link_local
            or ip.is_reserved or ip.is_multicast or ip.is_unspecified
        ):
            raise UnsafeURLError("private, loopback or reserved addresses are not allowed")


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Re-run the SSRF preflight on every redirect hop."""

    def __init__(self, max_hops: int = limits.URL_MAX_REDIRECTS):
        super().__init__()
        self.max_hops = max_hops
        self.hops = 0

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if self.hops >= self.max_hops:
            raise urllib.error.HTTPError(newurl, code, "too many redirects", headers, fp)
        self.hops += 1
        _assert_url_safe(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_url(url: str, max_bytes: int, timeout: float, deadline: float) -> str:
    """Download *url* into a temp file (keeps the URL's suffix for detection); caller deletes it."""
    _assert_url_safe(url)
    suffix = Path(urllib.parse.urlparse(url).path).suffix.lower()
    if len(suffix) > 10 or not suffix.replace(".", "").isalnum():
        suffix = ""
    req = urllib.request.Request(url, headers={"User-Agent": "thumbtool/1.0"})
    socket_timeout = min(limits.URL_TIMEOUT, max(timeout, 0.1))
    opener = urllib.request.build_opener(_SafeRedirectHandler())

    fd, tmp = tempfile.mkstemp(prefix="thumbtool_url_", suffix=suffix)
    total = 0
    state = {"expired": False}

    def _force_close(resp) -> None:
        """Wake a blocked read() at the deadline by shutting down its socket."""
        state["expired"] = True
        try:
            sock = getattr(getattr(getattr(resp, "fp", None), "raw", None), "_sock", None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()
        except Exception:
            pass
        try:
            resp.close()
        except Exception:
            pass

    timer: threading.Timer | None = None
    try:
        with os.fdopen(fd, "wb") as out, opener.open(req, timeout=socket_timeout) as resp:
            # A socket timeout only bounds a *single* recv; a slow-drip server can
            # keep read() alive indefinitely. This watchdog enforces total wall time.
            timer = threading.Timer(max(_remaining(deadline), 0.01), _force_close, args=(resp,))
            timer.daemon = True
            timer.start()
            declared = resp.headers.get("Content-Length")
            try:
                if declared and int(declared) > max_bytes:
                    raise _InputTooLarge(f"download exceeds max_bytes ({max_bytes})")
            except ValueError:
                pass
            while True:
                _check_deadline(deadline, "during download")
                chunk = resp.read(65536)
                if not chunk:
                    break
                total += len(chunk)
                if total > max_bytes:
                    raise _InputTooLarge(f"download exceeds max_bytes ({max_bytes})")
                out.write(chunk)
    except Exception as exc:
        try:
            os.remove(tmp)
        except OSError:
            pass
        if state["expired"]:
            raise _Timeout("time budget exhausted during download") from exc
        raise
    finally:
        if timer is not None:
            timer.cancel()
    return tmp


# --------------------------------------------------------------------------- #
# Decode
# --------------------------------------------------------------------------- #

def _decode_inproc(kind: str, path: str, size: int) -> Image.Image:
    fn = decoders.resolve(kind)
    # Extra per-process cap so 10 concurrent jobs cannot all decode bitmaps in RAM.
    with _INPROC_SEM:
        return fn(path, size)


def _kill_tree(proc: subprocess.Popen) -> None:
    """Kill the child *and* its descendants (Windows job-object equivalent)."""
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=5, creationflags=_CREATE_NO_WINDOW,
            )
        else:
            import signal
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception:
        pass
    try:
        proc.kill()
    except Exception:
        pass
    try:
        proc.wait(timeout=3)
    except Exception:
        pass


def _decode_isolated(kind: str, path: str, size: int, timeout: float) -> Image.Image:
    if timeout <= 0:
        raise _Timeout("time budget exhausted before starting decoder")
    with tempfile.TemporaryDirectory(prefix="thumbtool_") as td:
        out = os.path.join(td, "out.png")
        cmd = [
            sys.executable,
            "-m",
            _WORKER_MODULE,
            "--kind", kind,
            "--in", path,
            "--out", out,
            "--size", str(size),
        ]
        env = {k: os.environ[k] for k in _ENV_ALLOWLIST if k in os.environ}
        env["PYTHONPATH"] = _PKG_ROOT
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        # stderr goes to a temp *file*, so a chatty decoder cannot grow the
        # parent's memory without bound (unlike capture_output=True).
        with tempfile.TemporaryFile() as errf:
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.DEVNULL,
                stderr=errf,
                env=env,
                cwd=_PKG_ROOT,          # do not import from the caller's CWD
                creationflags=_CREATE_NO_WINDOW,
                start_new_session=(os.name != "nt"),
            )
            try:
                rc = proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired as exc:
                _kill_tree(proc)
                raise _Timeout(f"decoder '{kind}' exceeded {timeout:.1f}s budget") from exc
            errf.seek(0)
            err = errf.read(limits.MAX_STDERR_BYTES).decode("utf-8", errors="replace").strip()
        if rc != 0 or not os.path.exists(out):
            raise DecodeError(err.splitlines()[-1] if err else f"worker exited {rc}")
        im = Image.open(out)
        if not limits.pixel_budget_ok(im.width, im.height):
            raise DecodeError(f"worker output exceeds pixel budget ({im.width}x{im.height})")
        im.load()
        return im.convert("RGBA")


# --------------------------------------------------------------------------- #
# Parameter validation
# --------------------------------------------------------------------------- #

def _checked_size(size: int) -> int:
    if isinstance(size, bool):
        raise ValueError("size must be an integer, not bool")
    try:
        v = int(size)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("size must be a finite integer") from exc
    clamped = max(limits.MIN_SIZE, min(v, limits.MAX_SIZE))
    if clamped != v:
        warnings.warn(f"size {v} clamped to {clamped}", UserWarning, stacklevel=2)
    return clamped


def _checked_timeout(timeout: float) -> float:
    try:
        v = float(timeout)
    except (TypeError, ValueError) as exc:
        raise ValueError("timeout must be a finite positive number") from exc
    if not math.isfinite(v):
        raise ValueError("timeout must be a finite positive number")
    if v <= 0:
        warnings.warn("timeout clamped to 0.1s", UserWarning, stacklevel=2)
        return 0.1
    return v


def _checked_max_bytes(max_bytes: int) -> int:
    if isinstance(max_bytes, bool):
        raise ValueError("max_bytes must be a positive integer, not bool")
    try:
        v = int(max_bytes)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("max_bytes must be a positive integer") from exc
    if v <= 0:
        raise ValueError("max_bytes must be a positive integer")
    return v


def _is_deterministic_failure(exc: BaseException) -> bool:
    """Only reproducible decode failures belong in the negative cache."""
    return isinstance(exc, (DecodeError, UnsupportedFormatError))


def thumbnail(
    src: str,
    *,
    size: int = limits.DEFAULT_SIZE,
    fit: str = "contain",
    fmt: str = "png",
    max_bytes: int = limits.MAX_BYTES,
    timeout: float = limits.DEFAULT_TIMEOUT,
    isolate: bool | None = None,
    quality: int | None = None,
    lossless_webp: bool = False,
    queue_timeout: float = limits.QUEUE_TIMEOUT,
):
    """Generate a thumbnail for a local path or http(s) URL.

    Always returns a ThumbResult; decoding failures yield status="placeholder".
    Raises FileNotFoundError / IsADirectoryError / ValueError for caller errors.

    Jobs pass through a FIFO queue with at most `limits.CONCURRENCY` (10) jobs
    executing at once. Queue waiting is bounded by ``queue_timeout``; once a
    slot is granted, ``timeout`` budgets the actual work (download, decode,
    post-process). ``isolate=False`` is a debug escape hatch: in-process
    decoders cannot be interrupted from Python, so their wall time is not
    guaranteed (decoded image size is still budget-checked).
    """
    from .api import ThumbResult

    # ① strict parameter validation
    size = _checked_size(size)
    if not isinstance(fit, str):
        raise ValueError("fit must be a string")
    fit = (fit or "contain").lower()
    if fit not in limits.VALID_FITS:
        raise ValueError(f"fit must be one of {limits.VALID_FITS}")
    if not isinstance(fmt, str):
        raise ValueError("fmt must be a string")
    fmt = (fmt or "png").lower()
    if fmt == "jpeg":
        fmt = "jpg"
    if fmt not in ("png", "jpg", "webp"):
        raise ValueError("fmt must be png, jpg or webp")
    max_bytes = _checked_max_bytes(max_bytes)
    timeout = _checked_timeout(timeout)
    queue_timeout = _checked_timeout(queue_timeout)
    if quality is not None:
        if isinstance(quality, bool):
            raise ValueError("quality must be an integer in 1..100")
        try:
            quality = int(quality)
        except (TypeError, ValueError) as exc:
            raise ValueError("quality must be an integer in 1..100") from exc
        if not 1 <= quality <= 100:
            raise ValueError("quality must be an integer in 1..100")

    # ② local pre-check (fail fast on bad paths without occupying a queue slot)
    is_url = isinstance(src, str) and src.lower().startswith(("http://", "https://"))
    if not is_url:
        try:
            path = os.fspath(src)
        except TypeError as exc:
            raise ValueError("src must be a path-like object or URL string") from exc
        if not os.path.exists(path):
            raise FileNotFoundError(path)
        if os.path.isdir(path):
            raise IsADirectoryError(path)
    else:
        path = ""

    def _ph(ext: str, reason: str) -> "ThumbResult":
        enc = placeholder.placeholder_bytes(ext, size, fmt, quality=quality, lossless_webp=lossless_webp)
        return ThumbResult(enc.data, enc.mime, enc.width, enc.height, "placeholder", "placeholder", public_error(reason))

    # ③ FIFO queue admission: at most `limits.CONCURRENCY` (10) jobs run at once.
    # Waiting time uses queue_timeout (not the decode timeout), and queue
    # timeouts are never put into the negative cache.
    queue_deadline = time.monotonic() + queue_timeout
    while True:
        rem = queue_deadline - time.monotonic()
        if rem <= 0 or not GATE.acquire(rem):
            return _ph(
                "queue",
                f"queue timeout after {queue_timeout:.1f}s "
                f"(max {limits.CONCURRENCY} jobs running simultaneously)",
            )
        if _memory_ok():
            break
        # Free RAM below MIN_AVAILABLE_MEMORY: give the slot back and re-queue
        # rather than decoding into an out-of-memory condition.
        GATE.release()
        time.sleep(min(0.2, max(0.0, queue_deadline - time.monotonic())))

    # Execution budget starts once this job actually leaves the queue.
    deadline = time.monotonic() + timeout
    tmp_download: str | None = None
    try:
        if is_url:
            try:
                tmp_download = _fetch_url(src, max_bytes, timeout, deadline)
                path = tmp_download
            except Exception as exc:
                logger.debug("download failed for %r", src, exc_info=True)
                reason = public_error(
                    str(exc) if isinstance(exc, _InputTooLarge) else f"download failed: {exc}"
                )
                return _ph("url", reason)

        try:
            ext = Path(path).suffix.lower().lstrip(".")
            try:
                st = os.stat(path)
            except OSError as exc:
                return _ph(ext, str(exc))

            # ④ size gate (SageThumbs MaxSize)
            _check_deadline(deadline, "before detection")
            if st.st_size > max_bytes:
                return _ph(ext, f"file exceeds max_bytes ({st.st_size} > {max_bytes})")

            # ⑤ detect
            kind = detect.detect(path)
            if kind is None:
                return _ph(ext, "unsupported format")

            # ⑥ negative cache ("remembered failure")
            key = (
                os.path.abspath(path), st.st_mtime_ns, st.st_size,
                size, fit, fmt, max_bytes, round(timeout, 3),
                isolate, quality, bool(lossless_webp),
            )
            remembered = NEG_CACHE.hit(key)
            if remembered is not None:
                return _ph(ext, f"remembered failure: {remembered}")

            # ⑦ decode + ⑧ post-process (already inside the queue's slot)
            try:
                use_iso = _should_use_isolated(kind, path, isolate)
                decoder_name = kind
                _check_deadline(deadline, "before decode")
                if use_iso:
                    img = _decode_isolated(kind, path, size, _remaining(deadline))
                else:
                    img = _decode_inproc(kind, path, size)
                    _check_deadline(deadline, "after decode")
                _check_deadline(deadline, "before encoding")
                enc = postprocess.finalize(
                    img, size=size, fit=fit, fmt=fmt,
                    quality=quality, lossless_webp=lossless_webp,
                )
                _check_deadline(deadline, "after encoding")
                return ThumbResult(enc.data, enc.mime, enc.width, enc.height, "ok", decoder_name, None)
            except Exception as exc:  # noqa: BLE001
                msg = public_error(f"{type(exc).__name__}: {exc}")
                logger.debug("decode failed for %r: %s", path, exc, exc_info=True)
                if _is_deterministic_failure(exc):
                    NEG_CACHE.put(key, msg)
                return _ph(ext, msg)
        except Exception as exc:  # last-resort guard: the API contract never raises here
            logger.debug("unexpected pipeline error for %r: %s", path, exc, exc_info=True)
            return _ph("", f"internal error: {type(exc).__name__}")
    finally:
        GATE.release()
        if tmp_download:
            try:
                os.remove(tmp_download)
            except OSError:
                pass
