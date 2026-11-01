"""Explicit static-reference calibration; raw samples are never modified."""
from __future__ import annotations

import math
import numbers
import numpy as np


IMU_CHANNELS = ("ax", "ay", "az", "gx", "gy", "gz")
IMU_UNITS = {name: "m/s²" if name.startswith("a") else "rad/s" for name in IMU_CHANNELS}


def _finite_number(value, title):
    if isinstance(value, (bool, np.bool_)) or not isinstance(value, numbers.Real) or not math.isfinite(value):
        raise ValueError(title+"须为有限实数。")
    return float(value)


def validate_channel_metadata(channels, channel_units, active_channel, calibration, count):
    """Normalize optional IMU metadata for capture, project and CSV handoffs."""
    if channels is None:
        if channel_units is not None or active_channel is not None or calibration is not None:
            raise ValueError("没有六轴原始数据时不能单独附加通道或校准信息。")
        return dict(channels=None, channel_units=None, active_channel=None, calibration=None)
    if (isinstance(count, (bool, np.bool_)) or not isinstance(count, (int, np.integer))
            or not 1 <= count <= 150000):
        raise ValueError("六轴数据点数应为 1～150000 的整数。")
    if not isinstance(channels, dict) or set(channels) != set(IMU_CHANNELS):
        raise ValueError("六轴原始数据须完整包含 ax、ay、az、gx、gy、gz。")
    normalized = {}
    for name in IMU_CHANNELS:
        values = np.asarray(channels[name])
        if values.shape != (count,) or values.dtype.kind not in "fiu" or not np.all(np.isfinite(values)):
            raise ValueError("每个六轴通道须与时间等长，且只包含有限实数。")
        if isinstance(channels[name], (list, tuple)) and any(isinstance(v, (bool, np.bool_)) for v in channels[name]):
            raise ValueError("六轴通道不能使用布尔值作为测量。")
        normalized[name] = values.astype(float).tolist()
    if channel_units is not None and channel_units != IMU_UNITS:
        raise ValueError("六轴单位须为 ax/ay/az=m/s²，gx/gy/gz=rad/s；请先换算为 SI。")
    active_channel = "gz" if active_channel is None else active_channel
    if active_channel not in IMU_CHANNELS:
        raise ValueError("当前分析通道须为六轴中的一个。")
    applied = None
    if calibration is not None:
        allowed = {"offsets", "reference", "std", "interval", "samples", "assumption"}
        if not isinstance(calibration, dict) or set(calibration)-allowed:
            raise ValueError("六轴校准信息字段无效。")
        applied = {}
        for key in ("offsets", "reference", "std"):
            mapping = calibration.get(key, {})
            if not isinstance(mapping, dict) or set(mapping)-set(IMU_CHANNELS):
                raise ValueError("校准只允许六轴名称。")
            applied[key] = {name:_finite_number(value, "校准系数") for name,value in mapping.items()}
        if any(value < 0 for value in applied["std"].values()):
            raise ValueError("静止标准差不能为负数。")
        if any(name.startswith("a") and name not in applied["reference"] for name in applied["offsets"]):
            raise ValueError("加速度校准须记录含重力的静止参考值。")
        if "interval" in calibration:
            interval = calibration["interval"]
            if not isinstance(interval, dict) or set(interval) != {"start", "end"}:
                raise ValueError("校准区间须有 start 与 end。")
            start, end = (_finite_number(interval[key], "校准时间") for key in ("start", "end"))
            if start > end:
                raise ValueError("校准起点不能晚于终点。")
            applied["interval"] = {"start":start,"end":end}
        if "samples" in calibration:
            samples = calibration["samples"]
            if isinstance(samples, bool) or not isinstance(samples, (int, np.integer)) or not 5 <= samples <= 150000:
                raise ValueError("校准样本数须为 5～150000 的整数。")
            applied["samples"] = int(samples)
        if "assumption" in calibration:
            assumption = calibration["assumption"]
            if not isinstance(assumption, str) or len(assumption) > 500:
                raise ValueError("校准前提须为不超过 500 字的说明。")
            applied["assumption"] = assumption
    return dict(channels=normalized, channel_units=dict(IMU_UNITS), active_channel=active_channel, calibration=applied)


def estimate_static_offsets(t, channels, start, end, expected=None):
    """Estimate measurement - known static reference on a user-chosen interval.

    This does not detect that the instrument is stationary. Acceleration has a
    gravity component, so each accelerometer axis needs an explicit reference;
    only angular-rate channels default to the static reference zero.
    """
    times = np.asarray(t, dtype=float)
    if (times.ndim != 1 or len(times) < 5 or not np.all(np.isfinite(times))
            or np.max(abs(times)) > 1e100 or np.any(np.diff(times) <= 0)):
        raise ValueError("校准需要至少 5 个时间递增的有效采样。")
    start, end = float(start), float(end)
    if not math.isfinite(start) or not math.isfinite(end) or start > end:
        raise ValueError("静止区间起止时间无效。")
    selected = (times >= start) & (times <= end)
    count = int(np.count_nonzero(selected))
    if count < 5:
        raise ValueError("静止区间至少应包含 5 个采样点。")
    if not isinstance(channels, dict) or not channels:
        raise ValueError("请选择至少一个六轴通道。")
    expected = {} if expected is None else dict(expected)
    offsets, references, deviations = {}, {}, {}
    for name, series in channels.items():
        if name not in IMU_CHANNELS:
            raise ValueError("静止校准只支持 ax、ay、az、gx、gy、gz。")
        values = np.asarray(series, dtype=float)
        if values.shape != times.shape or not np.all(np.isfinite(values)) or np.max(abs(values)) > 1e100:
            raise ValueError("通道样本必须与时间一一对应且为有限数。")
        if name.startswith("a") and name not in expected:
            raise ValueError("加速度含重力分量，请填写当前姿态下该轴的静止期望值；不能默认扣成零。")
        reference = float(expected.get(name, 0.))
        if not math.isfinite(reference) or abs(reference) > 1e100:
            raise ValueError("静止期望值必须是有限数。")
        sample = values[selected]
        # Center first so identical small readings have exactly zero spread.
        anchor = float(sample[0])
        mean = anchor+float(np.mean(sample-anchor))
        offsets[name] = mean-reference
        references[name] = reference
        deviations[name] = float(np.sqrt(np.mean((sample-mean)**2)))
    return {"offsets": offsets, "reference": references, "std": deviations,
            "interval": {"start": start, "end": end}, "samples": count,
            "assumption": "用户确认所选区间静止；本功能不自动证明静止或器件无漂移"}


def apply_offsets(channels, offsets):
    """Return calibrated copies, preserving every supplied raw array."""
    result = {}
    for name, series in channels.items():
        values = np.asarray(series, dtype=float)
        offset = float(offsets.get(name, 0.))
        if values.ndim != 1 or not np.all(np.isfinite(values)) or not math.isfinite(offset):
            raise ValueError("通道或零偏不是有效有限数。")
        result[name] = values.copy()-offset
    return result
