import ctypes
import json
import os
import subprocess
from pathlib import Path

from control_core import PRESETS, export_c, simulate

ROOT = Path(__file__).resolve().parent
GCC = Path("D:/tools/JetBrains/CLion 2025.3.2/bin/mingw/bin/gcc.exe")


class PidState(ctypes.Structure):
    _fields_ = [(name, ctypes.c_float) for name in ("integral", "derivative", "previous")] + [("ready", ctypes.c_int)]


class ControlState(ctypes.Structure):
    _fields_ = [("outer", PidState), ("inner", PidState)]


def main():
    env = dict(os.environ, PATH=str(GCC.parent) + os.pathsep + os.environ.get("PATH", ""))
    results = []
    for index, (name, config) in enumerate(PRESETS.items()):
        if config.controller != "pid":
            continue
        folder = ROOT / "verification" / f"c_case_{index}"
        folder.mkdir(parents=True, exist_ok=True)
        header, source = export_c(config)
        (folder / "control_pid.h").write_text(header, encoding="utf-8")
        (folder / "control_pid.c").write_text(source, encoding="utf-8")
        library_path = folder / "control_pid.dll"
        subprocess.run([str(GCC), "-shared", "-std=c99", "-Wall", "-Wextra", "-Werror",
                        str(folder / "control_pid.c"), "-o", str(library_path)], env=env, check=True, capture_output=True)
        library = ctypes.CDLL(str(library_path))
        library.Control_Reset.argtypes = [ctypes.POINTER(ControlState)]
        library.Control_Update.argtypes = [ctypes.POINTER(ControlState)] + [ctypes.c_float] * 3
        library.Control_Update.restype = ctypes.c_float
        state = ControlState()
        library.Control_Reset(ctypes.byref(state))
        trace = simulate(config)
        differences = []
        for reference, measured, rate, expected in zip(trace.r, trace.measured, trace.rate, trace.u):
            actual = library.Control_Update(ctypes.byref(state), reference, measured, rate)
            differences.append(abs(actual - expected))
        error = max(differences)
        # C 使用 float32，仿真使用 float64；禁用抗饱和时长期累加会放大舍入差。
        # 允许差值为执行量上限的 0.02%，同时保留每个工况的实际最大差值。
        tolerance = max(1.0, config.limit) * 0.0002
        assert error < tolerance, (name, error, tolerance)
        state.outer.integral = 100
        assert library.Control_Update(ctypes.byref(state), float("nan"), 0, 0) == 0
        assert state.outer.integral == 0
        results.append({"case": name, "samples": len(trace.t), "max_abs_difference": error,
                        "float32_tolerance": tolerance, "invalid_input_reset": "passed"})
    output = {"compiler": str(GCC), "flags": "-shared -std=c99 -Wall -Wextra -Werror", "cases": results}
    (ROOT / "verification" / "c_parity.json").write_text(json.dumps(output, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(output, ensure_ascii=False))


if __name__ == "__main__":
    main()
