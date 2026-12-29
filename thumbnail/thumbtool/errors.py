"""Exception types used across decoders and the pipeline."""
from __future__ import annotations

import re

from . import limits


class DecodeError(Exception):
    """Raised when a decoder cannot produce an image for the input."""


class UnsupportedFormatError(DecodeError):
    """Raised when no decoder is registered for the detected format."""


class UnsafeURLError(ValueError):
    """Raised when a URL fails the SSRF preflight check."""


class BudgetExceeded(Exception):
    """Internal: a decode/read exceeded its byte or pixel budget."""


_WIN_PATH = re.compile(r"[A-Za-z]:[\\/][^\s'\"<>,;)\]]*")
_URL_CRED = re.compile(r"(?i)\b(https?|ftp)://[^\s/@]+:[^\s/@]+@")
_URI_PATH = re.compile(r"(?i)\b(?:file|https?)://[^\s'\"<>,;)\]]+")


def public_error(msg: object) -> str:
    """Strip local paths / URL credentials before an error leaves the library.

    Full detail stays in the debug log; only this sanitised string goes into
    ThumbResult.error, CLI stdout and --json output.
    """
    text = str(msg)
    text = _URL_CRED.sub(lambda m: f"{m.group(1)}://***@", text)
    text = _URI_PATH.sub("<url>", text)
    text = _WIN_PATH.sub("<path>", text)
    text = re.sub(r"(?<![\w.])/(?:Users|home|tmp|var|etc)/[^\s'\"<>,;)\]]+", "<path>", text)
    text = " ".join(text.split())
    return text[: limits.MAX_ERROR_LEN]
