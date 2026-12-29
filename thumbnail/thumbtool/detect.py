"""Format detection: extension table first, then magic-byte sniffing of the head window.

Mirrors the stream-sniffing step of SageThumbs 2K (first 0x1000 bytes are read to
identify the real content instead of trusting the extension alone).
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
    if head[:4] == b"RIFF" and head[8:12] == b"CDR":
        return "riff"

    low = head.lower()
    if b"<svg" in low:
        return "svg"
    if b"autocad binary dxf" in low:
        return "dxf"
    if b"0\r\nsection" in low or b"0\nsection" in low:
        return "dxf"

    # HP-GL / HP-GL2 plotter text: optional ESC%0B prefix, then IN; ... PU/PD ...
    body = head
    if body.startswith(b"\x1b%0B"):
        body = body[4:]
    body = body.lstrip()
    up = body.upper()
    if up.startswith(b"IN;") or up.startswith(b"IN\r") or up.startswith(b"IN\n"):
        return "plt"
    if b"PU" in up and b"PD" in up and b";" in up:
        return "plt"
    return None


def read_head(path: str | Path, n: int = limits.HEAD_BYTES) -> bytes:
    try:
        with open(path, "rb") as f:
            return f.read(n)
    except OSError:
        return b""


def detect(path: str | Path) -> str | None:
    """Return the decoder kind for *path*, or None if unsupported."""
    ext = Path(path).suffix.lower().lstrip(".")
    kind_ext = EXT_TO_KIND.get(ext)
    head = read_head(path, limits.HEAD_BYTES)
    s = sniff(head)
    if s == "zip":
        return "cdr" if kind_ext == "cdr" else kind_ext
    if s == "riff":
        return "cdr"
    if s:
        return s
    return kind_ext
