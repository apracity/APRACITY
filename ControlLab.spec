# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build for the Windows desktop application.

Build with:
    python -m PyInstaller --noconfirm --clean ControlLab.spec

The result is a one-folder distribution in ``dist/ControlLab``.  Read-only
assets and protocol templates are bundled; writable session data goes to
``%LOCALAPPDATA%\\ControlLab`` at runtime (see ``paths.py``).
"""
from pathlib import Path

ROOT = Path(SPECPATH)

datas = [
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "examples"), "examples"),
    (str(ROOT / "protocol.md"), "."),
    (str(ROOT / "exports" / "telemetry"), "exports/telemetry"),
]

a = Analysis(
    ["app.py"],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=["serial", "serial.tools.list_ports"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["pytest", "IPython", "matplotlib", "pandas"],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="ControlLab",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    icon=str(ROOT / "assets" / "control_lab_black_yellow.ico"),
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="ControlLab",
)
