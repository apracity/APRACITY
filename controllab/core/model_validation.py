"""Independent free-run checks with fixed identified parameters; no refitting."""
from __future__ import annotations

import math
import numpy as np

from controllab.core.model_identification import PHYSICAL_REPLAY_METHODS, simulate_fitted


def _correlations(residual, inputs, lags):
    # Scale before centering/squaring so large engineering-unit offsets do not
    # overflow. These are descriptive free-run diagnostics, not innovation tests.
    e = residual/(float(np.max(abs(residual))) or 1.)
    u = inputs/(float(np.max(abs(inputs))) or 1.)
    e, u = e-np.mean(e), u-np.mean(u)
    ee, uu = float(e@e), float(u@u)
    auto, cross = [], []
    for lag in range(lags+1):
        auto.append(float(e[lag:]@e[:len(e)-lag]/ee) if ee > 1e-28 else 0.)
        cross.append(float(e[lag:]@u[:len(u)-lag]/math.sqrt(ee*uu)) if ee > 1e-28 and uu > 1e-28 else 0.)
    return np.arange(lags+1), np.asarray(auto), np.asarray(cross)


def validate_independent(result, t, u, y, *, initial_y=None, initial_rate=0.,
                         open_loop=False, lags=30, training_record=None):
    """Evaluate another record using fixed model and explicit initial conditions.

    The default output initial condition uses only the first new measurement.
    It is excluded from error/correlation scores; later measurements never feed
    back into the replay. Initial rate is explicit, default zero, not estimated
    from test outputs. ACF/cross-correlation are diagnostic plots, never a
    general pass/fail whiteness or causal-independence assertion.
    """
    try:
        arrays = [np.asarray(v, dtype=float) for v in (t, u, y)]
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("独立复验需要数值时间、实际输入 u 和测量 y。") from exc
    if any(v.ndim != 1 for v in arrays) or len({len(v) for v in arrays}) != 1 or not 30 <= len(arrays[0]) <= 150000:
        raise ValueError("独立复验需要等长的一维 t/u/y，包含 30～150000 点。")
    times, inputs, actual = arrays
    if any(not np.all(np.isfinite(v)) or np.max(abs(v)) > 1e100 for v in arrays):
        raise ValueError("复验数据必须有限且绝对值不超过 1e100，请检查单位与异常值。")
    if np.any(np.diff(times) <= 0):
        raise ValueError("独立复验时间须严格递增，不能重复或倒序。")
    if isinstance(lags, (bool, np.bool_)) or not isinstance(lags, (int, np.integer)) or not 1 <= lags <= 1000:
        raise ValueError("相关滞后数须为 1～1000 的整数。")
    if training_record is not None:
        previous = [training_record.get(key) for key in ("t", "u", "y")]
        same_values = all(value is not None and np.array_equal(value, current) for value, current in zip(previous[1:], arrays[1:]))
        old_t = np.asarray(previous[0], dtype=float) if previous[0] is not None else np.array([])
        same_clock = (old_t.shape == times.shape and np.allclose(old_t-old_t[0], times-times[0], rtol=1e-10, atol=1e-12))
        if same_values and same_clock:
            raise ValueError("这份数据与拟合区间完全相同，不能作为独立复验；请另采一组记录。")
    try:
        start = float(actual[0] if initial_y is None else initial_y)
        rate = float(initial_rate)
    except (ValueError, TypeError, OverflowError) as exc:
        raise ValueError("复验初始输出与变化率须为有限数值。") from exc
    if not math.isfinite(start) or not math.isfinite(rate):
        raise ValueError("复验初始输出与变化率须为有限数值。")
    # Physical models have explicit state semantics; discrete ARX retains its
    # identified recurrence and therefore requires the original sample period.
    if result.stats.get("method") in PHYSICAL_REPLAY_METHODS:
        from controllab.core.model_selection import replay_model
        predicted = np.asarray(replay_model(times, inputs, result, initial_y=start, initial_rate=rate))
    else:
        predicted = np.asarray(simulate_fitted(times, inputs, result, initial_y=start))
    if not np.all(np.isfinite(predicted)) or np.max(abs(predicted)) > 1e150:
        raise ValueError("模型复验回放超出有限数值范围。")
    residual = actual-predicted
    valid = slice(1, None)
    scale = max(1., float(np.max(abs(actual[valid]))), float(np.max(abs(predicted[valid]))))
    scaled_error = residual[valid]/scale
    rmse = float(np.sqrt(np.mean(scaled_error**2))*scale)
    variance = float(np.mean(((actual[valid]-np.mean(actual[valid]))/scale)**2))
    r2 = float(1-np.mean(scaled_error**2)/variance) if variance > 1e-28 else None
    segments = []
    for indices in np.array_split(np.arange(1, len(times)), 3):
        segments.append({"start_s": float(times[indices[0]]-times[0]), "end_s": float(times[indices[-1]]-times[0]),
                         "rmse": float(np.sqrt(np.mean((residual[indices]/scale)**2))*scale)})
    lag_count = min(int(lags), len(times)//4)
    output_scale = max(float(np.max(abs(actual))), float(np.max(abs(predicted)))) or 1.
    correlation_resolvable = float(np.max(abs(residual[valid]))) > 32*np.finfo(float).eps*output_scale
    lag, autocorr, inputcorr = _correlations(residual[valid] if correlation_resolvable else np.zeros(len(times)-1), inputs[valid], lag_count)
    notes = ["固定模型参数自由回放；首个测量只用于初始输出并从误差统计排除，初始变化率由设置给定，未重新拟合。",
             "记录独立性由另一次采集保证；文件名或数值不同本身不能证明数据独立。",
             "记录前输入按首值保持；初态或输入历史不符也可能形成暂态残差。",
             "自由回放残差不是一步预测创新；相关图和约 95% 参考线仅作诊断线索，不构成模型正确性的证明。"]
    notes.append("已声明开环/外部激励，可结合残差与过去输入的相关性排查遗漏动态。" if open_loop else
                 "未声明开环：反馈中的输入可与噪声相关，不据此作输入独立性或因果判定。")
    if not correlation_resolvable:
        notes.append("剩余误差接近当前输出量级的浮点舍入精度，相关系数不作解释。")
    return {"t": times-times[0], "u": inputs.copy(), "actual": actual.copy(), "predicted": predicted,
            "residual": residual, "rmse": rmse, "r2": r2, "segments": segments,
            "lags": lag, "autocorrelation": autocorr, "input_correlation": inputcorr,
            "correlation_reference": float(1.96/math.sqrt(len(times)-1)),
            "correlation_resolvable": correlation_resolvable,
            "initial_y": start, "initial_rate": rate, "first_sample_excluded": True,
            "parameters_refitted": False, "open_loop": bool(open_loop), "notes": notes}
