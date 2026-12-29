"""Public API surface: ThumbResult dataclass and thumbnail() wrapper."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass
class ThumbResult:
    data: bytes
    mime: str
    width: int
    height: int
    status: Literal["ok", "placeholder"]
    decoder: str
    error: str | None = None

    @property
    def ok(self) -> bool:
        return self.status == "ok"


def thumbnail(src: str, **kwargs) -> ThumbResult:
    from .pipeline import thumbnail as _thumbnail

    return _thumbnail(src, **kwargs)