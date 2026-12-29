"""Subprocess worker: `python -m thumbtool.worker --kind <k> --in <f> --out <png> --size <n>`.

Each heavy decoder (svg / dxf / plt / cdr / dst) is executed here so a hang, a
crash or an OOM only loses this one call; the parent enforces a wall-clock
timeout and kills the child (the same isolation idea as SageThumbs 2K's
worker subprocesses + job object).
"""

from __future__ import annotations

import argparse
import os
import sys
import time

from . import decoders


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="thumbtool.worker")
    ap.add_argument("--kind", required=True)
    ap.add_argument("--in", dest="src", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--size", type=int, default=256)
    args = ap.parse_args(argv)

    try:
        # test hook: lets the test-suite exercise the parent's kill-on-timeout path
        if os.environ.get("THUMBTOOL_TEST_HANG") == args.kind:
            time.sleep(120)

        fn = decoders.resolve(args.kind)
        img = fn(args.src, args.size).convert("RGBA")
        img.save(args.out, format="PNG")
        return 0
    except Exception as exc:  # noqa: BLE001 - worker reports everything to the parent
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())