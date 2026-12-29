"""Shared constants for the thumbnail pipeline."""
from __future__ import annotations

MAX_BYTES = 200 * 1024 * 1024        # input file size gate (like SageThumbs MaxSize)
MAX_SVG_BYTES = 20 * 1024 * 1024     # SVG source size limit (after decompression for svgz)
MAX_CDR_ENTRY = 50 * 1024 * 1024     # max uncompressed single entry read from a CDR zip
MAX_CDR_TOTAL = 100 * 1024 * 1024    # cumulative unpack budget across CDR preview candidates
MAX_CDR_SCAN_BYTES = 64 * 1024 * 1024  # cap on raw bytes held for embedded-preview scanning
MAX_TIFF_COMPAT_BYTES = 64 * 1024 * 1024  # cap for the multichannel TIFF compatibility reader

# Pixel budget: never mutate Pillow's process-wide Image.MAX_IMAGE_PIXELS.
# Keep this at/below Pillow's own default (~89.5M) so parent and worker agree.
MAX_DECODE_PIXELS = 89_000_000
MAX_RENDER_PIXELS = 16_000_000       # max rasterised SVG pixels
MAX_RENDER_EDGE = 8192               # max rasterised SVG edge

DEFAULT_SIZE = 256
MIN_SIZE = 16
MAX_SIZE = 4096

DEFAULT_TIMEOUT = 10.0               # wall-clock budget per call (like deadline.rs)
WORKER_TIMEOUT = 10.0                # default subprocess budget

CONCURRENCY = 10                     # max images processed at once (rest queue FIFO)
QUEUE_TIMEOUT = 30.0                 # max seconds a caller may sit in the queue
INPROC_SLOTS = 4                     # extra cap on concurrent *in-process* decodes
INPROC_PIXEL_LIMIT = 20_000_000      # larger rasters decode in an isolated subprocess
INPROC_MAX_FILE_BYTES = 32 * 1024 * 1024  # larger files decode in an isolated subprocess
MIN_AVAILABLE_MEMORY = 1024 ** 3     # hold queue admission if system free RAM drops below
NEG_CACHE_MAX = 256                  # remembered-failure entries
NEG_CACHE_TTL = 300.0                # seconds

URL_TIMEOUT = 15.0                   # upper bound for a single socket operation
URL_MAX_REDIRECTS = 3
URL_ALLOWED_PORTS = (80, 443)
URL_HOST_ALLOWLIST: tuple[str, ...] = ()   # empty = allow any public host
HEAD_BYTES = 4096                    # magic sniff window

MAX_STDERR_BYTES = 8192              # cap on worker stderr read back by the parent
MAX_ERROR_LEN = 300                  # cap on externally visible error strings

VALID_FITS = ("contain", "cover")
VALID_FORMATS = ("png", "jpg", "jpeg", "webp")


def pixel_budget_ok(width: int, height: int) -> bool:
    """True when a decode of this size is inside the pixel budget."""
    return width > 0 and height > 0 and width * height <= MAX_DECODE_PIXELS
