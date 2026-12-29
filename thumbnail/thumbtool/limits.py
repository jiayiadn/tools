"""Shared constants for the thumbnail pipeline."""

from __future__ import annotations

MAX_BYTES = 200 * 1024 * 1024        # input file size gate (like SageThumbs MaxSize)
MAX_SVG_BYTES = 20 * 1024 * 1024     # SVG source size limit
MAX_CDR_ENTRY = 50 * 1024 * 1024     # max uncompressed single entry read from a CDR zip
MAX_IMAGE_PIXELS = 200_000_000       # Pillow decompression-bomb guard

DEFAULT_SIZE = 256
MAX_SIZE = 4096

DEFAULT_TIMEOUT = 10.0               # wall-clock budget per call (like deadline.rs)
WORKER_TIMEOUT = 10.0                # default subprocess budget

CONCURRENCY = 4                      # decode admission slots
NEG_CACHE_MAX = 256                  # remembered-failure entries
NEG_CACHE_TTL = 300.0                # seconds

URL_TIMEOUT = 15.0                   # seconds for URL fetch (connect/read)
HEAD_BYTES = 4096                    # magic sniff window

VALID_FITS = ("contain", "cover")
VALID_FORMATS = ("png", "jpg", "jpeg", "webp")
