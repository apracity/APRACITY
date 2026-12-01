"""Replay only the PID recurrence against one completed simulator trace."""
import csv
import io

from controllab.core.control_core import pid_loops


COLUMNS = ("reference", "measurement", "error", "p", "i", "d", "requested", "limited",
           "separation_block", "antiwindup_block")


def pid_breakdown(config, trace, loop):
    if config.controller != "pid":
        raise ValueError("请先运行 PID 仿真。")
    valid = ("outer", "inner") if config.cascade else ("single",)
    if loop not in valid:
        raise ValueError("请为本次响应选择有效的控制环。")
    if not trace.t or any(len(x) != len(trace.t) for x in (trace.r, trace.measured, trace.rate, trace.u)):
        raise ValueError("仿真记录的采样通道不完整。")
    outer, inner = pid_loops(config)
    channels = {name: [] for name in COLUMNS}
    def record(*values):
        for key, value in zip(COLUMNS, values):
            channels[key].append(value)
    outer_log = None if loop == "inner" else record
    for r, y, rate, original in zip(trace.r, trace.measured, trace.rate, trace.u):
        command = outer.step(r, y, record=outer_log)
        if config.cascade:
            command = inner.step(command, rate, record=record if loop == "inner" else None)
        if command != original:
            raise ValueError("该记录与控制参数无法逐拍复现，请重新运行仿真。")
    return channels


def diagnostic_csv(times, channels):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(("time_s", *COLUMNS))
    for row in zip(times, *(channels[key] for key in COLUMNS)):
        writer.writerow([int(x) if isinstance(x, bool) else format(x, ".12g") for x in row])
    return stream.getvalue()
