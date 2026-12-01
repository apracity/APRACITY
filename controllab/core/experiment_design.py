"""Bounded excitation previews; these are commands, never measured responses."""
from __future__ import annotations

import math
import numpy as np


def excitation_plan(kind="multistep", duration=12., dt=.02, amplitude=1., bias=0.,
                    hold=.6, f_start=.2, f_end=5., seed=20261031):
    """Create a deterministic step, binary, sine or linear swept-sine command.

    ``amplitude`` is the maximum deviation from ``bias``. The time grid does
    not exceed duration. Selecting this preview never sends device commands.
    """
    if kind not in ("step", "sine", "multistep", "prbs", "chirp"):
        raise ValueError("请选择单阶跃、稳态正弦、多阶跃、伪随机二值或线性扫频。")
    numbers = {}
    for name, value in (("duration", duration), ("dt", dt), ("amplitude", amplitude), ("bias", bias)):
        if isinstance(value, (bool, np.bool_)):
            raise ValueError("幅值、偏置、采样周期与时长须为有限数值。")
        try:
            numbers[name] = float(value)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError("幅值、偏置、采样周期与时长须为有限数值。") from exc
    duration, dt, amplitude, bias = (numbers[key] for key in ("duration", "dt", "amplitude", "bias"))
    if not all(math.isfinite(x) for x in numbers.values()):
        raise ValueError("幅值、偏置、采样周期与时长须为有限数值。")
    if not 1e-5 <= dt <= 10 or not 0 < duration <= 3600:
        raise ValueError("采样周期须为 0.00001～10 s，时长须大于 0 且不超过 3600 s。")
    if not 0 < amplitude <= 1e6 or abs(bias)+amplitude > 1e6:
        raise ValueError("幅值须大于 0，偏置加幅值的绝对范围不得超过 1000000；请换算设备单位。")
    count = math.floor(duration/dt+1e-9)+1
    if not 30 <= count <= 150000:
        raise ValueError("输入规划须包含 30～150000 个采样点，请调整时长或采样周期。")
    times = np.arange(count, dtype=float)*dt
    if kind in ("sine", "chirp"):
        try:
            start = float(f_start)
            end = float(f_end) if kind == "chirp" else start
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError("频率须为有限数值。") from exc
        if not 0 < start <= end < .5/dt or (kind == "chirp" and start == end):
            raise ValueError("使用低于采样率一半的正频率；线性扫频的起点须小于终点。")
        phase = 2*np.pi*(start*times+(end-start)*times**2/(2*duration))
        values = bias+amplitude*np.sin(phase)
        if kind == "sine":
            parameters = {"frequency_hz": start}
            description = f"固定正弦 {start:g} Hz；记录到稳态，并保留至少三个周期计算频响。"
        else:
            parameters = {"start_hz": start, "end_hz": end}
            description = f"线性扫频 {start:g}～{end:g} Hz；按对象带宽选频段。"
    else:
        try:
            hold = float(hold)
        except (ValueError, TypeError, OverflowError) as exc:
            raise ValueError("保持时间须为有限数值。") from exc
        if kind == "step":
            if not math.isfinite(hold):
                raise ValueError("阶跃时刻须为有限数值。")
            onset = int(np.searchsorted(times, hold))
            if onset < 3 or count-onset < 20:
                raise ValueError("请保留至少 3 个阶跃前采样点及 20 个阶跃后采样点。")
            values = np.full(count, bias, dtype=float)
            values[onset:] += amplitude
            parameters = {"step_time_s": float(times[onset])}
            description = f"单阶跃在 {times[onset]:g} s 发生；实际采样需记录到输出稳定。"
        else:
            if not math.isfinite(hold) or hold < dt or duration < 4*hold:
                raise ValueError("保持时间不得小于采样周期，记录至少覆盖四个保持区间。")
            block = np.floor(times/hold+1e-10).astype(int)
            if kind == "multistep":
                levels = np.array([0., 1., 0., -.6, .6, -1., 0., .8])
                values = bias+amplitude*levels[block % len(levels)]
                description = "多阶跃；保持时间需覆盖对象主要过渡过程，可比较不同幅值的响应。"
            else:
                if isinstance(seed, (bool, np.bool_)) or not isinstance(seed, (int, np.integer)) or not 0 <= seed < 2**32:
                    raise ValueError("随机种子须为 0～4294967295 的整数。")
                levels = np.random.default_rng(int(seed)).choice([-1., 1.], int(block[-1])+1)
                values = bias+amplitude*levels[block]
                description = "固定种子的伪随机二值输入；保持时间决定切换速度，不保证覆盖对象全部动态。"
            parameters = {"hold_s": hold, "seed": int(seed) if kind == "prbs" else None}
    changes = int(np.count_nonzero(np.diff(values)))
    return {"t": times, "u": values, "kind": kind, "dt": dt, "duration": float(times[-1]),
            "amplitude": amplitude, "bias": bias, "parameters": parameters,
            "input_changes": changes, "description": description,
            "note": "这里只规划实际输入 u，不生成测量 y；先确认设备单位、限幅与允许运动范围，再在设备端执行并同步采集 u/y。"}
