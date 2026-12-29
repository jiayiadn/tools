"""Test-only worker that hangs, used to exercise the parent's kill-on-timeout path.

Kept out of the shipping package so no environment variable can trigger a
sleep in production.
"""
from __future__ import annotations

import time

from thumbtool.worker import main

if __name__ == "__main__":
    time.sleep(120)
    raise SystemExit(main())
