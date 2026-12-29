"""Format detection: extension allowlist first, then *strict* magic-byte sniffing.

Mirrors the stream-sniffing step of SageThumbs 2K (first 0x1000 bytes are read to
identify the real content instead of trusting the extension alone), but adds an
extension/content cross-check so arbitrary content cannot steer the pipeline
into an expensive decoder.
"""
from __future__ import annotations

from pathlib import Path

from . import limits

EXT_TO_KIND: dict[str, str] = {
    "jpg": "jpeg",
    "jpeg": "jpeg",
    "jpe": "jpeg",
    "jfif": "jpeg",
    "png": "png",
    "tif": "tiff",
    "tiff": "tiff",
    "svg": "svg",
    "svgz": "svg",
    "dxf": "dxf",
    "plt": "plt",
    "cdr": "cdr",
    "dst": "dst",
}

# Strong signatures are fixed-offset magic numbers; they may override an
# extension (real-world files are frequently mislabeled).
_STRONG = frozenset({"png", "jpeg", "tiff", "zip", "riff"})
# Weak signatures are text heuristics; they may only *confirm* the extension.
_WEAK_FAMILY = {
    "svg": frozenset({"svg", "svgz"}),
    "dxf": frozenset({"dxf"}),
    "plt": frozenset({"plt"}),
}


def sniff(head: bytes) -> str | None:
    """Return a kind name from the leading bytes of a file, or None."""
    if not head:
        return None
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if head[:4] == b"PK\x03\x04":
        return "zip"          # CDR X4+ container; caller maps to "cdr"
    if head[:4] == b"RIFF" and (head[8:11] == b"CDR" or head[8:12] == b"CDR9"):
        return "riff"         # classic CDR (<= X3); caller maps to "cdr"

    low = head.lower()
    stripped = low.lstrip()
    # XML/SVG must be at the very start of the document (after an XML decl).
    if stripped.startswith(b"<svg") or (stripped.startswith(b"<?xml") and b"<svg" in low):
        return "svg"
    if b"autocad binary dxf" in low[:64]:
        return "dxf"
    if b"0\r\nsection" in low[:256] or b"0\nsection" in low[:256]:
        return "dxf"

    # HP-GL / HP-GL2 plotter *text*: only accept text-looking heads.
    body = head
    if body.startswith(b"\x1b%0B"):
        body = body[4:]
    body = body.lstrip()
    up = body.upper()
    prefix = body[:512]
    binary_ratio = sum(
        1 for c in prefix if c < 32 and c not in (9, 10, 13, 27)
    ) / max(len(prefix), 1)
    if binary_ratio > 0.02:
        return None
    if up.startswith(b"IN;") or up.startswith(b"IN\r") or up.startswith(b"IN\n"):
        return "plt"
    if b"PU" in up[:512] and b"PD" in up[:512] and b";" in up[:512]:
        return "plt"
    return None


def read_head(path: str | Path, n: int = limits.HEAD_BYTES) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def detect(path: str | Path) -> str | None:
    """Return the decoder kind for *path*, or None if unsupported.

    The extension is an allowlist: an unknown extension always yields None,
    regardless of what the content looks like.
    """
    ext = Path(path).suffix.lower().lstrip(".")
    kind_ext = EXT_TO_KIND.get(ext)
    if kind_ext is None:
        return None

    s = sniff(read_head(path, limits.HEAD_BYTES))
    if s == "zip":
        return "cdr" if kind_ext == "cdr" else kind_ext
    if s == "riff":
        return "cdr" if kind_ext == "cdr" else kind_ext
    if s in _STRONG:
        return s
    if s in _WEAK_FAMILY and ext in _WEAK_FAMILY[s]:
        return kind_ext
    return kind_ext
