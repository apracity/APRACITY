"""Small, validated input/output identification for the local laboratory.

ARX convention: y[k+1] = a*y[k] + b*u[k-d] + c.  The input at t[k]
acts over [t[k], t[k+1]); d=0 therefore means zero physical transport
delay, rather than a one-sample transport delay.  The equivalent first-order
continuous model uses exact zero-order-hold conversion, not Euler conversion.

Numerical and model conventions checked against primary documentation:
https://numpy.org/doc/stable/reference/generated/numpy.linalg.lstsq.html
https://www.mathworks.com/help/ident/ref/arx.html
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field


import numpy as np


TEXTBOOK_METHODS = frozenset({"step_63", "step_peak"})
PHYSICAL_REPLAY_METHODS = TEXTBOOK_METHODS | {"auto"}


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


def _coefficients(u, y, delay, train_end):
    k = np.arange(delay, train_end - 1)
    if len(k) < 12:
        raise ValueError("训练段有效方程不足。")
    columns = np.column_stack((y[k], u[k - delay]))
    means = np.mean(columns, axis=0)
    centered = columns - means
    scales = np.max(np.abs(centered), axis=0)
    if np.any(scales <= np.maximum(1.0, np.abs(means)) * 1e-12):
        raise ValueError("训练段激励不足；请让输入在前 70% 数据中多次改变。")
    target = y[k + 1]
    target_mean = float(np.mean(target))
    target_scale = float(np.max(np.abs(target - target_mean)))
    if target_scale <= max(1.0, abs(target_mean)) * 1e-12:
        raise ValueError("训练段输出变化不足。")
    design = np.column_stack((centered / scales, np.ones(len(k))))
    coefficients, _, rank, singular = np.linalg.lstsq(
        design, (target - target_mean) / target_scale, rcond=None
    )
    condition = float(singular[0] / singular[-1]) if singular[-1] else math.inf
    if rank != 3 or not math.isfinite(condition) or condition > 1e8:
        raise ValueError("输入与输出回归列相关性过高，无法唯一辨识；请采集不同幅值或多次变化的输入。")
    a, b = coefficients[:2] * target_scale / scales
    intercept = target_mean + float(coefficients[2]) * target_scale - a * means[0] - b * means[1]
    if not all(math.isfinite(float(value)) for value in (a, b, intercept)):
        raise ValueError("回归系数超出数值范围，请先缩放数据单位。")
    return float(a), float(b), float(intercept), condition


def _arx_predictions(u, y, a, b, intercept, delay):
    warmup = delay + 1
    fitted, one_step = list(map(float, y[:warmup])), list(map(float, y[:warmup]))
    for k in range(delay, len(y) - 1):
        predicted = a * fitted[-1] + b * float(u[k - delay]) + intercept
        one = a * float(y[k]) + b * float(u[k - delay]) + intercept
        if not math.isfinite(predicted) or not math.isfinite(one):
            raise ValueError("候选模型自由运行发散，不能给出有限预测。")
        fitted.append(predicted)
        one_step.append(one)
    return fitted, one_step


def _quality_stats(t, u, y, fitted, one_step, train_end, warmup):
    train_rmse, train_r2 = _scores(y[warmup:train_end], fitted[warmup:train_end])
    val_rmse, val_r2 = _scores(y[train_end:], fitted[train_end:])
    one_rmse, one_r2 = _scores(y[train_end:], one_step[train_end:])
    full_span = float(np.max(y) - np.min(y))
    normalizer = max(float(np.std(y[train_end:])), 0.05 * full_span, 1e-12)
    excitation_scale = max(1.0, float(np.max(np.abs(u))))
    validation_excited = float(np.ptp(u[train_end:])) > 1e-8 * excitation_scale
    dt, uniform = _sampling(t)
    return {
        "sample_count": len(t), "dt": dt, "uniform_sampling": uniform,
        "train_end": train_end, "warmup_samples": warmup,
        "train_rmse": train_rmse, "train_r2": train_r2,
        "validation_rmse": val_rmse, "validation_r2": val_r2,
        "one_step_rmse": one_rmse, "one_step_r2": one_r2,
        "validation_normalized_rmse": val_rmse / normalizer,
        "quality_good": val_rmse / normalizer <= 0.5,
        "validation_input_excited": validation_excited,
    }


def _mapping(a, b, intercept, dt, delay):
    stable = abs(a) < 1
    signed_gain = b / (1 - a) if a != 1 else None
    positive = signed_gain is not None and math.isfinite(signed_gain) and signed_gain > 0
    mapping_valid = 0 < a < 1 and positive
    if mapping_valid:
        gain, tau, transport, offset = signed_gain, -dt / math.log(a), delay * dt, intercept / (1 - a)
        mapping_valid = all(math.isfinite(v) for v in (gain, tau, transport, offset))
    if not mapping_valid:
        gain = tau = transport = offset = None
    return gain, tau, transport, offset, {
        "stable": stable, "positive_gain": positive, "mapping_valid": mapping_valid,
        "discrete_steady_gain": signed_gain,
    }


def identify_model(t, u, y, method="arx", max_delay=10, cancel_event=None):
    """Estimate an affine first-order model without using held-out outputs to fit.

    ARX searches integer *additional* transport delays d.  Parameters are fitted
    on the first 70% of the samples; the final 30% select the delay by free-run
    RMSE.  Those samples are held out from coefficient fitting, but are used in
    model selection, so this is not an unbiased test on a fresh experiment.
    """
    if cancel_event is not None and cancel_event.is_set():
        from controllab.core.control_core import SimulationCancelled
        raise SimulationCancelled()
    if method == "auto":
        from controllab.core.model_selection import identify_candidates
        return identify_candidates(t, u, y, max_delay=max_delay, cancel_event=cancel_event)
    if method not in TEXTBOOK_METHODS | {"arx", "step"}:
        raise ValueError("辨识方法请选择教材阶跃、带时延阶跃、一阶最小二乘或自动比较。")
    if isinstance(max_delay, bool) or not isinstance(max_delay, (int, np.integer)) or not 0 <= max_delay <= 30:
        raise ValueError("最大时延搜索范围应为 0～30 个采样点的整数。")
    t, u, y = _data(t, u, y)
    if method in TEXTBOOK_METHODS:
        from controllab.core.textbook_identification import identify_textbook_step
        return identify_textbook_step(t, u, y, method, cancel_event=cancel_event)
    dt, uniform = _sampling(t)
    if method == "step":
        return _identify_step(t, u, y)
    if not uniform:
        raise ValueError("ARX 需要等间隔采样（当前时间间隔偏差超过 0.1%）。请在数据处理中按固定周期重采样，再辨识；软件不会静默改动时间轴。")
    train_end = int(len(t) * 0.7)
    candidates, errors = [], []
    searched_delay = min(int(max_delay), train_end - 13)
    for delay in range(searched_delay + 1):
        if cancel_event is not None and cancel_event.is_set():
            from controllab.core.control_core import SimulationCancelled
            raise SimulationCancelled()
        try:
            a, b, intercept, condition = _coefficients(u, y, delay, train_end)
            fitted, one_step = _arx_predictions(u, y, a, b, intercept, delay)
            score, _ = _scores(y[train_end:], fitted[train_end:])
            if math.isfinite(score):
                candidates.append((score, delay, a, b, intercept, condition, fitted, one_step))
        except (ValueError, np.linalg.LinAlgError) as exc:
            errors.append(str(exc))
    if not candidates:
        reason = errors[0] if errors else "没有可用的时延候选。"
        raise ValueError("不能可靠辨识：" + reason)
    # Numeric ties use the shorter delay; avoid an arbitrary longer delay on
    # essentially noise-free data where several candidates have tiny errors.
    best_error = min(row[0] for row in candidates)
    tie_tolerance = max(1e-12, float(np.ptp(y)) * 1e-10)
    best = min((row for row in candidates if row[0] <= best_error + tie_tolerance), key=lambda row: row[1])
    _, delay, a, b, intercept, condition, fitted, one_step = best
    gain, tau, transport, offset, flags = _mapping(a, b, intercept, dt, delay)
    stats = _quality_stats(t, u, y, fitted, one_step, train_end, delay + 1)
    stats.update(flags)
    stats.update({
        "method": "arx", "delay_samples": delay, "condition_number": condition,
        "max_delay_requested": int(max_delay), "max_delay_searched": searched_delay,
        "candidate_count": len(candidates), "validation_used_for_selection": True,
        "parameters_fit_on_validation": False,
    })
    transferable = flags["mapping_valid"] and stats["quality_good"]
    lines = [
        "前 70% 数据拟合一阶动态模型，后 30% 仅用于自由运行验证和时延选择；验证段不重新代入实测输出。",
        f"前 {delay + 1} 点为实测初始状态，不计入拟合评分。输出偏置按 y = K·u + offset 定义。",
        "该结果假设线性、时不变及输入输出同步；测量噪声可能使普通 ARX 最小二乘产生偏差。",
    ]
    if not flags["mapping_valid"]:
        lines.append("离散系数不能转换为正增益、稳定的一阶惯性对象；保留诊断曲线，禁止直接送入控制仿真。")
    elif not stats["quality_good"]:
        lines.append("留出验证误差偏大，一阶模型不足以解释当前数据；请检查时间对齐、干扰和数据区间，暂不直接采用。")
    if not stats["validation_input_excited"]:
        lines.append("验证段输入没有明显变化，只能检验该段衰减或稳态表现；请补充独立的变化输入实验。")
    lines.append("验证数据参与时延选择，最终参数仍应通过另一组新采集数据复核；不保证适用于所有对象。")
    return IdentificationResult("first", gain, tau, transport, offset, a, b, intercept,
                                fitted, one_step, stats, "\n".join(lines), bool(transferable))


def _continuous_interval(events, u, start, end, value, gain, tau, offset):
    # events[j] is the time when u[j] reaches the object. Before the available
    # history, hold u[0]. A search avoids O(n^2) work on long imported records.
    source = max(0, int(np.searchsorted(events, start, side="right")) - 1)
    event = max(1, source + 1)
    while event < len(events) and events[event] < end:
        switch = max(start, float(events[event]))
        equilibrium = gain * float(u[source]) + offset
        value = equilibrium + (value - equilibrium) * math.exp(-(switch - start) / tau)
        start, source = switch, event
        event += 1
    equilibrium = gain * float(u[source]) + offset
    value = equilibrium + (value - equilibrium) * math.exp(-(end - start) / tau)
    if not math.isfinite(value):
        raise ValueError("模型响应超出数值范围。")
    return float(value)


def _zoh_response(t, u, initial_y, gain, tau, delay, offset):
    """Integrate the continuous first-order model at exact delayed input events."""
    out, events = [float(initial_y)], np.asarray(t) + delay
    for start, end in zip(t, t[1:]):
        out.append(_continuous_interval(events, u, float(start), float(end), out[-1], gain, tau, offset))
    return out


def _identify_step(t, u, y):
    from controllab.core.control_core import Trace, identify_first_order

    estimated = identify_first_order(Trace(list(t), [0.0] * len(t), list(y), list(u), list(y), [0.0] * len(t)))
    onset = next(i for i in range(1, len(u)) if abs(u[i] - u[i - 1]) > 0.01 * float(np.ptp(u)))
    initial = float(np.mean(y[:onset]))
    gain, tau, delay = (float(estimated[key]) for key in ("gain", "tau", "delay"))
    offset = initial - gain * float(u[0])
    dt, uniform = _sampling(t)
    a = math.exp(-dt / tau)
    b, intercept = gain * (1 - a), offset * (1 - a)
    fitted = _zoh_response(t, u, float(y[0]), gain, tau, delay, offset)
    # Single-step estimates use the measured output at each interval boundary.
    one_step, events = [float(y[0])], t + delay
    for k in range(len(t) - 1):
        one_step.append(_continuous_interval(events, u, float(t[k]), float(t[k + 1]), float(y[k]), gain, tau, offset))
    stats = _quality_stats(t, u, y, fitted, one_step, int(len(t) * 0.7), 1)
    stats.update({
        "method": "step", "stable": True, "positive_gain": gain > 0,
        "mapping_valid": gain > 0, "delay_samples": delay / dt,
        "condition_number": None, "validation_used_for_selection": False,
        "parameters_fit_on_validation": True, "independent_validation": False,
        "discrete_steady_gain": gain,
    })
    explanation = (
        "单阶跃 28.3% / 63.2% 交点法估计 K、τ、L，需要开环、近似单调且末段已经稳定。\n"
        "本方法使用整段阶跃及末段稳态值；图中后 30% 为回放误差，不属于独立留出验证。\n"
        "连续模型按原始时间间隔及延迟后的输入切换时刻精确回放；a、b 为中位采样周期下的等效系数。\n"
        "输出偏置按 y = K·u + offset 定义；请再采一组不同输入验证模型。"
    )
    transferable = gain > 0 and stats["quality_good"]
    if gain <= 0:
        gain = tau = delay = offset = None
        explanation += "\n估计为负增益对象，当前正增益控制模板不能直接采用。"
    return IdentificationResult("first", gain, tau, delay, offset, a, b, intercept,
                                fitted, one_step, stats, explanation, bool(transferable))


def simulate_fitted(t, u, result: IdentificationResult, initial_y=None):
    """Replay a model; explicit initial_y holds input u[0] before the record.

    Without initial_y, ARX retains the measured warmup prefix stored in result.
    The returned series always has the same length as t. No measured samples
    after that prefix are fed back into a free-run replay.
    """
    if result.stats.get("method") in PHYSICAL_REPLAY_METHODS:
        from controllab.core.model_selection import replay_model
        return replay_model(t, u, result, initial_y=initial_y)
    try:
        times, inputs = np.asarray(t, dtype=float), np.asarray(u, dtype=float)
    except (ValueError, TypeError) as exc:
        raise ValueError("回放需要数值时间和输入。") from exc
    if times.ndim != 1 or inputs.ndim != 1 or len(times) != len(inputs) or len(times) < 2:
        raise ValueError("回放时间和输入应为等长的一维序列，至少 2 点。")
    if not np.all(np.isfinite(times)) or not np.all(np.isfinite(inputs)) or np.any(np.diff(times) <= 0):
        raise ValueError("回放时间应严格递增，时间和输入都必须为有限值。")
    initial = float(result.fit_y[0] if initial_y is None else initial_y)
    if not math.isfinite(initial):
        raise ValueError("初始输出应为有限值。")
    if result.stats["method"] == "step":
        if result.gain is None:
            raise ValueError("该模型不能映射为当前连续一阶对象。")
        return _zoh_response(times, inputs, initial, result.gain, result.tau, result.delay, result.offset)
    dt, uniform = _sampling(times)
    if not uniform or not math.isclose(dt, result.stats["dt"], rel_tol=0.001, abs_tol=1e-9):
        raise ValueError("ARX 回放采样周期必须与辨识时相同。")
    delay = int(result.stats["delay_samples"])
    warmup = delay + 1 if initial_y is None else 1
    if warmup > len(times):
        raise ValueError("回放数据长度不足以覆盖模型时延。")
    values = list(result.fit_y[:warmup]) if initial_y is None else [initial]
    for k in range(warmup - 1, len(times) - 1):
        value = result.a * values[-1] + result.b * float(inputs[max(0, k - delay)]) + result.intercept
        if not math.isfinite(value):
            raise ValueError("模型回放发散，不能给出有限曲线。")
        values.append(value)
    return values
