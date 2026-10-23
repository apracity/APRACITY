"""Filesystem locations that work both from source and from a frozen build.

Source runs keep the historical ``<project>/data`` directory and read assets
from the project root.  A PyInstaller build reads bundled resources from
``sys._MEIPASS`` and writes user state under ``%LOCALAPPDATA%\\ControlLab`` so
the application still works when installed under Program Files.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path


def bundle_dir() -> Path:
    """Directory containing bundled read-only resources."""
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", None)
        if base:
            return Path(base)
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[1]


def resource_path(*parts: str) -> Path:
    """Resolve a read-only resource shipped with the app or source tree."""
    return bundle_dir().joinpath(*parts)


def data_dir() -> Path:
    """Writable per-user state directory (created on demand)."""
    if getattr(sys, "frozen", False):
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA")
        root = Path(base) / "ControlLab" if base else Path.home() / ".controllab"
    else:
        root = Path(__file__).resolve().parents[1] / "data"
    root.mkdir(parents=True, exist_ok=True)
    return root
