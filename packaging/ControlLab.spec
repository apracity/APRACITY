# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build for the Windows desktop application.

Build with:
    python -m PyInstaller --noconfirm --clean packaging/ControlLab.spec

The result is a one-folder distribution in ``dist/ControlLab``.  Read-only
assets and protocol templates are bundled; writable session data goes to
``%LOCALAPPDATA%\\ControlLab`` at runtime (see ``controllab/paths.py``).
"""
from pathlib import Path

ROOT = Path(SPECPATH).resolve().parent

datas = [
    (str(ROOT / "examples" / "diagrams"), "examples/diagrams"),
    (str(ROOT / "examples" / "discrete_pid.cldiagram.json"), "examples"),
    (str(ROOT / "examples" / "servo_step.csv"), "examples"),
    (str(ROOT / "examples" / "servo_step.clab.json"), "examples"),
    (str(ROOT / "assets" / "control_lab_black_yellow.ico"), "assets"),
    (str(ROOT / "examples" / "open_loop_step.csv"), "examples"),
    (str(ROOT / "docs" / "protocol.md"), "docs"),
    (str(ROOT / "docs" / "parameter_protocol.md"), "docs"),
    (str(ROOT / "resources" / "telemetry" / "clab_parameters.c"), "resources/telemetry"),
    (str(ROOT / "resources" / "telemetry" / "clab_parameters.h"), "resources/telemetry"),
    (str(ROOT / "resources" / "telemetry" / "clab_telemetry.c"), "resources/telemetry"),
    (str(ROOT / "resources" / "telemetry" / "clab_telemetry.h"), "resources/telemetry"),
    (str(ROOT / "LICENSE"), "."),
]

a = Analysis(
    [str(ROOT / "app.py")],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "serial",
        "serial.tools.list_ports",
        "scipy.spatial.transform._rotation_groups",
    ],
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
