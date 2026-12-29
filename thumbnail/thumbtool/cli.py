"""CLI entry point: `thumb <src> [-o out.png] [-s 256] ...`"""
from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
import urllib.parse
from pathlib import Path

from . import __version__, limits
from .api import thumbnail
from .errors import public_error


def _default_out(src: str, fmt: str) -> str:
    ext = "jpg" if fmt == "jpg" else fmt
    if src.lower().startswith(("http://", "https://")):
        name = os.path.basename(urllib.parse.urlparse(src).path) or "download"
        stem = Path(name).stem or "download"
        return str(Path.cwd() / f"{stem}.thumb.{ext}")
    p = Path(src)
    return str(p.with_name(f"{p.stem}.thumb.{ext}"))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="thumb",
        description="Generate a thumbnail for jpg/jpeg/png/tif/svg/dxf/plt/cdr/dst files.",
    )
    p.add_argument("src", help="local file path or http(s) URL")
    p.add_argument("-o", "--out", help="output image path (default: <name>.thumb.<ext> beside source)")
    p.add_argument("-s", "--size", type=int, default=limits.DEFAULT_SIZE, help="max edge / canvas size in px (default 256)")
    p.add_argument("--fit", choices=list(limits.VALID_FITS), default="contain")
    p.add_argument("--format", dest="fmt", choices=["png", "jpg", "jpeg", "webp"], default="png")
    p.add_argument("--timeout", type=float, default=limits.DEFAULT_TIMEOUT, help="execution budget in seconds (after leaving the queue)")
    p.add_argument("--queue-timeout", type=float, default=limits.QUEUE_TIMEOUT, help="max seconds to wait in the FIFO queue")
    p.add_argument("--max-bytes", type=int, default=limits.MAX_BYTES, help="max input size in bytes")
    p.add_argument("--quality", type=int, default=None, help="JPEG/WebP quality 1..100 (default 85/80)")
    p.add_argument("--lossless-webp", action="store_true", help="use lossless WebP encoding")
    p.add_argument("--json", action="store_true", help="print result metadata as JSON")
    p.add_argument("--no-isolate", action="store_true", help="decode in-process (debug; no wall-clock guarantee)")
    p.add_argument("-V", "--version", action="version", version=f"thumbtool {__version__}")
    return p


def _atomic_write(out: str, data: bytes) -> None:
    """Write via a sibling temp file + replace so a failure never truncates `out`."""
    parent = Path(out).parent
    parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".thumbtool_", suffix=".tmp", dir=str(parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, out)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    fmt = "jpg" if args.fmt == "jpeg" else args.fmt

    try:
        res = thumbnail(
            args.src,
            size=args.size,
            fit=args.fit,
            fmt=fmt,
            max_bytes=args.max_bytes,
            timeout=args.timeout,
            queue_timeout=args.queue_timeout,
            isolate=False if args.no_isolate else None,
            quality=args.quality,
            lossless_webp=args.lossless_webp,
        )
    except (FileNotFoundError, IsADirectoryError) as exc:
        print(f"thumb: cannot read source: {public_error(exc)}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"thumb: {exc}", file=sys.stderr)
        return 1
    except TypeError as exc:
        print(f"thumb: invalid source: {public_error(exc)}", file=sys.stderr)
        return 1

    out = args.out or _default_out(args.src, fmt)
    # Never let -o destroy the source file or write through a symlink.
    if os.path.islink(out):
        print(f"thumb: refusing to write through a symlink: {out}", file=sys.stderr)
        return 1
    if not (isinstance(args.src, str) and args.src.lower().startswith(("http://", "https://"))):
        try:
            if os.path.realpath(out) == os.path.realpath(args.src):
                print("thumb: output path equals source path, refusing to overwrite", file=sys.stderr)
                return 1
        except OSError:
            pass

    try:
        _atomic_write(out, res.data)
    except OSError as exc:
        print(f"thumb: cannot write {out}: {public_error(exc)}", file=sys.stderr)
        return 1

    meta = {
        "status": res.status,
        "decoder": res.decoder,
        "mime": res.mime,
        "width": res.width,
        "height": res.height,
        "bytes": len(res.data),
        "output": out,
        "error": res.error,
    }
    if args.json:
        print(json.dumps(meta, ensure_ascii=False))
    else:
        tail = f" error={res.error}" if res.error else ""
        print(f"{out}  [{res.status}] decoder={res.decoder} {res.width}x{res.height}{tail}")
    return 0 if res.status == "ok" else 2


if __name__ == "__main__":
    raise SystemExit(main())
