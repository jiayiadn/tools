"""Decoder registry: kind -> (module name, isolate in subprocess by default)."""

from __future__ import annotations

import importlib
from typing import Callable

from PIL import Image

from ..errors import UnsupportedFormatError

# kind -> (module, callable name, isolate)
REGISTRY: dict[str, tuple[str, str, bool]] = {
    "jpeg": ("raster", "decode", False),
    "png": ("raster", "decode", False),
    "tiff": ("raster", "decode", False),
    "svg": ("svg", "decode", True),
    "dxf": ("dxf", "decode", True),
    "plt": ("plt", "decode", True),
    "cdr": ("cdr", "decode", True),
    "dst": ("dst", "decode", True),
}


def info(kind: str) -> tuple[str, str, bool]:
    try:
        return REGISTRY[kind]
    except KeyError as exc:
        raise UnsupportedFormatError(f"no decoder for kind {kind!r}") from exc


def resolve(kind: str) -> Callable[[str, int], Image.Image]:
    module_name, attr, _ = info(kind)
    mod = importlib.import_module(f".{module_name}", __name__)
    return getattr(mod, attr)


def should_isolate(kind: str) -> bool:
    return info(kind)[2]