"""Result schema, input checks and fit scores shared by all identification methods."""
from __future__ import annotations

from dataclasses import dataclass, field
import math

import numpy as np


@dataclass
class IdentificationResult:
    model_kind: str
    gain: float | None
    tau: float | None
    delay: float | None
    offset: float | None
    a: float
    b: float
    intercept: float
    fit_y: list[float]
    one_step_y: list[float]
    stats: dict
    explanation: str
    transferable: bool
    wn: float | None = None
    zeta: float | None = None
    initial_output: float | None = None
    initial_rate: float = 0.0
    recommended_config: dict = field(default_factory=dict)
    candidates: list[dict] = field(default_factory=list)


def _data(t, u, y):
    try:
        arrays = [np.asarray(values, dtype=float) for values in (t, u, y)]
    except (TypeError, ValueError) as exc:
        raise ValueError("时间、输入 u、输出 y 必须为数值序列。") from exc
    if any(values.ndim != 1 for values in arrays):
        raise ValueError("时间、输入 u、输出 y 必须为一维序列。")
    if len({len(values) for values in arrays}) != 1 or len(arrays[0]) < 30:
        raise ValueError("辨识需要等长的时间、输入 u、输出 y，且至少有 30 个采样点。")
    if any(not np.all(np.isfinite(values)) for values in arrays):
        raise ValueError("辨识数据含空值或非有限数值，请先在数据处理中清理。")
    gaps = np.diff(arrays[0])
    if not np.all(np.isfinite(gaps)) or np.any(gaps <= 0):
        raise ValueError("时间必须严格递增，不能重复或倒序。")
    for values, name in zip(arrays[1:], ("输入 u", "输出 y")):
        scale = max(1.0, float(np.max(np.abs(values))))
        span = float(np.max(values)) - float(np.min(values))
        if not math.isfinite(span):
            raise ValueError(f"{name} 数值跨度过大，请先换算单位或去除异常值。")
        if span <= 1e-12 * scale:
            raise ValueError(f"{name} 基本不变，无法分离增益和偏置；请采集包含输入变化及输出过渡的数据。")
    return arrays


def _sampling(t):
    gaps = np.diff(t)
    dt = float(np.median(gaps))
    tolerance = max(1e-9, dt * 0.001)
    return dt, bool(np.max(np.abs(gaps - dt)) <= tolerance)


def _scores(actual, predicted):
    # Work in scaled units so a large DC offset does not overflow squared sums.
    actual, predicted = np.asarray(actual), np.asarray(predicted)
    residual = actual - predicted
    scale = max(1.0, float(np.max(np.abs(actual))), float(np.max(np.abs(predicted))))
    error = float(np.mean((residual / scale) ** 2))
    variance = float(np.mean(((actual - np.mean(actual)) / scale) ** 2))
    rmse = math.sqrt(error) * scale
    if variance <= 1e-30:
        r2 = 1.0 if error <= 1e-30 else 0.0
    else:
        r2 = 1.0 - error / variance
    return float(rmse), float(r2)
