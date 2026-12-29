"""Exception types used across decoders and the pipeline."""

from __future__ import annotations


class DecodeError(Exception):
    """Raised when a decoder cannot produce an image for the input."""


class UnsupportedFormatError(DecodeError):
    """Raised when no decoder is registered for the detected format."""
