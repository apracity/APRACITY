"""Evidence from original acquisition timestamps; no resampling or device I/O.

Times are in seconds and must be device/sample timestamps, not substituted host
arrival times.  Supplied transport counters describe their source session; they
are never added to sequence gaps observed in this record window.  Spectral and
correlation results are omitted when sample timing is not sufficiently uniform.
"""
from __future__ import annotations

from dataclasses import dataclass
from numbers import Real
import math

import numpy as np
from scipy import signal

from controllab.core.control_core import SimulationCancelled


MAX_SAMPLES = 150000
_UINT32 = 0xFFFFFFFF
_HALF32 = 0x80000000
_TRANSPORT_KEYS = ("accepted", "malformed", "crc_errors", "sequence_gaps",
                   "duplicates", "out_of_order", "buffer_overflow", "queue_dropped")


@dataclass
class AcquisitionHealth:
    stats: dict
    warnings: list[str]
    rows: list[dict]
    explanation: str


def _cancel(event):
    if event is not None and event.is_set():
        raise SimulationCancelled()


def _array(values, name, *, optional=False):
    if optional and values is None:
        return None
    if isinstance(values, (str, bytes, dict)):
        raise ValueError(f"{name} 必须是一维有限数值序列。")
    if isinstance(values, (list, tuple)) and any(isinstance(v, (bool, np.bool_)) for v in values):
        raise ValueError(f"{name} 不能包含布尔值。")
    try:
        raw = np.asarray(values)
        if raw.dtype.kind not in "iuf" or raw.ndim != 1:
            raise ValueError()
        result = raw.astype(float)
    except (ValueError, TypeError, OverflowError):
        raise ValueError(f"{name} 必须是一维有限实数序列，不能含布尔值或文字。") from None
    if not np.all(np.isfinite(result)) or (result.size and np.max(np.abs(result)) > 1e100):
        raise ValueError(f"{name} 必须有限，且绝对值不能超过 1e100。")
    return result


def _positive(value, name):
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} 必须是有限正数。")
    value = float(value)
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} 必须是有限正数。")
    return value


def _ratio(numerator, denominator, name):
    with np.errstate(over="ignore", divide="ignore", invalid="ignore"):
        result = float(np.float64(numerator)/np.float64(denominator))
    if not math.isfinite(result):
        raise ValueError(f"{name} 超出可分析的数值范围，请核对时间或频率单位。")
    return result


def _transport(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("transport_stats 必须是计数字典。")
    result = {}
    for key in _TRANSPORT_KEYS:
        if key not in value:
            continue
        item = value[key]
        if isinstance(item, bool) or not isinstance(item, Real) or not math.isfinite(float(item)):
            raise ValueError(f"transport_stats.{key} 必须是非负整数。")
        if int(item) != item or not 0 <= item <= 2**63-1:
            raise ValueError(f"transport_stats.{key} 必须是非负整数。")
        result[key] = int(item)
    return result


def _sequence(seq, count, cancel_event):
    if seq is None:
        return {"sequence_available": False, "sequence_missing_count": None,
                "sequence_forward_gap_count": None,
                "sequence_duplicate_count": None, "sequence_out_of_order_count": None,
                "sequence_wrap_count": None, "sequence_scope": None}
    raw = _array(seq, "序号 seq")
    if len(raw) != count or np.any(raw != np.floor(raw)) or np.any(raw < 0) or np.any(raw > _UINT32):
        raise ValueError("seq 必须与 t 等长，且每项是 uint32 整数。")
    values = [int(v) for v in raw]
    gaps = duplicates = backwards = wraps = 0
    for k, (previous, current) in enumerate(zip(values, values[1:])):
        if k % 2048 == 0:
            _cancel(cancel_event)
        step = (current-previous) & _UINT32
        if step == 0:
            duplicates += 1
        elif step >= _HALF32:
            backwards += 1
        else:
            gaps += step-1
            wraps += int(current < previous)
    # A backwards/reset sequence cannot support a total missing-frame count.
    return {"sequence_available": True, "sequence_missing_count": gaps if not backwards else None,
            "sequence_forward_gap_count": gaps, "sequence_duplicate_count": duplicates,
            "sequence_out_of_order_count": backwards, "sequence_wrap_count": wraps,
            "sequence_scope": "record_window"}


def _spectrum(values, fs):
    """Hann-windowed, demeaned one-sided power; scale avoids overflow."""
    scale = float(np.max(np.abs(values)))
    centered = values/scale if scale else values.copy()
    centered = centered-float(np.mean(centered))
    if float(np.max(np.abs(centered))) <= 1e-12:
        return None
    transformed = np.fft.rfft(centered*np.hanning(len(values)))
    power = np.abs(transformed)**2
    if len(values) % 2 == 0:
        power[1:-1] *= 2
    else:
        power[1:] *= 2
    power[0] = 0.
    total = float(np.sum(power))
    if total <= 0:
        return None
    frequencies = np.fft.rfftfreq(len(values), 1/fs)
    peak = int(np.argmax(power))
    return {"dominant_frequency_hz": float(frequencies[peak]),
            "dominant_band_energy_ratio": float(np.sum(power[max(1, peak-1):peak+2])/total),
            "high_frequency_energy_ratio": float(np.sum(power[frequencies >= .4*fs])/total)}


def analyze_acquisition(t, y, u=None, r=None, seq=None, declared_dt=None,
                        bandwidth_hz=None, transport_stats=None, cancel_event=None):
    """Inspect 2..150000 unmodified samples and return JSON-safe evidence.

    Invalid/nonfinite fields raise ValueError. Duplicate/backward timestamps are
    reportable errors: no sorting, interpolation, frequency or effective rate is
    fabricated. ``jitter_cv`` is a fraction, not a percentage. Uniform means all
    gaps lie within max(1e-9 s, 0.1% median gap), an analysis tolerance only.
    ``bandwidth_hz`` is user/model supplied, never inferred from a noisy peak.
    """
    times, ys = _array(t, "时间 t"), _array(y, "输出 y")
    us, refs = _array(u, "输入 u", optional=True), _array(r, "参考 r", optional=True)
    n = len(times)
    if not 2 <= n <= MAX_SAMPLES or len(ys) != n or any(v is not None and len(v) != n for v in (us, refs)):
        raise ValueError("t/y/可选 u/r 应等长，且包含 2～150000 个采样点。")
    dt = None if declared_dt is None else _positive(declared_dt, "声明采样周期 declared_dt（秒）")
    bw = None if bandwidth_hz is None else _positive(bandwidth_hz, "带宽 bandwidth_hz（Hz）")
    counters = _transport(transport_stats)
    _cancel(cancel_event)
    gaps = np.diff(times)
    if not np.all(np.isfinite(gaps)):
        raise ValueError("时间间隔超出有限数值范围，请换算时间单位。")
    duplicate = int(np.count_nonzero(gaps == 0))
    backward = int(np.count_nonzero(gaps < 0))
    valid_timing = duplicate+backward == 0
    warnings = ["时序体检使用传入的原始时间戳；请确认其为设备采样时间。PC 接收时间包含缓冲和传输调度，不能替代设备时间。"]
    stats = {"sample_count": n, "timestamp_source": "provided_sample_timestamps",
             "duration": float(times[-1]-times[0]) if valid_timing else None,
             "timestamps_valid": valid_timing, "nonpositive_gap_count": duplicate+backward,
             "duplicate_timestamp_count": duplicate, "backward_timestamp_count": backward,
             "observed_min_gap": float(np.min(gaps)), "observed_max_gap": float(np.max(gaps)),
             "mean_dt": None, "median_dt": None, "std_dt": None, "min_dt": None, "max_dt": None,
             "jitter_cv": None, "p95_gap": None, "p99_gap": None, "max_gap": None,
             "max_relative_jitter": None, "effective_fs": None, "declared_dt": dt,
             "dt_ratio": None, "irregular": None, "bandwidth_hz": bw,
             "samples_per_bandwidth": None, "sampling_risk": "unknown",
             "spectrum_available": False, "spectrum_reason": "时间戳无效，未计算频谱。",
             "dominant_frequency_hz": None, "dominant_band_energy_ratio": None,
             "high_frequency_energy_ratio": None, "high_frequency_start_hz": None,
             "correlation_available": False, "correlation_peak_lag_s": None,
             "correlation_peak": None, "correlation_search_lag_s": None,
             "transport_stats": counters, "transport_stats_scope": "provided_transport_session" if counters else None}
    stats.update(_sequence(seq, n, cancel_event))
    rows = []
    def row(code, label, value, unit="", severity="info"):
        rows.append(dict(code=code, label=label, value=value, unit=unit, severity=severity))
    row("sample_count", "原始样本数", n, "点")
    row("timestamp_source", "时间来源", "传入的设备/采样时间戳；需核对来源")
    if not valid_timing:
        row("invalid_timestamps", "时间戳错误", f"重复 {duplicate}，倒序 {backward}", "处", "error")
        warnings.append("时间戳存在重复或倒序：未排序、未插值，采样率、频谱、相关峰均不计算。请核对设备时钟分辨率、重启和导出顺序。")
    else:
        mean_dt, median_dt = float(np.mean(gaps)), float(np.median(gaps))
        std_dt = float(np.std(gaps))
        fs = _ratio(1., mean_dt, "采样频率")
        max_relative = _ratio(float(np.max(np.abs(gaps-median_dt))), median_dt, "间隔相对变化")
        irregular = max_relative > max(.001, 1e-9/median_dt)
        stats.update(mean_dt=mean_dt, median_dt=median_dt, std_dt=std_dt,
                     min_dt=float(np.min(gaps)), max_dt=float(np.max(gaps)), jitter_cv=std_dt/mean_dt,
                     p95_gap=float(np.percentile(gaps, 95)), p99_gap=float(np.percentile(gaps, 99)),
                     max_gap=float(np.max(gaps)), max_relative_jitter=max_relative,
                     effective_fs=fs, dt_ratio=_ratio(median_dt, dt, "周期比") if dt is not None else None,
                     irregular=bool(irregular), high_frequency_start_hz=.4*fs)
        row("effective_fs", "有效采样频率（总间隔倒数）", fs, "Hz")
        row("mean_dt", "平均间隔", mean_dt, "s")
        row("median_dt", "中位间隔", median_dt, "s")
        row("std_dt", "间隔标准差", std_dt, "s")
        row("min_dt", "最小间隔", stats["min_dt"], "s")
        row("max_gap", "最大间隔", stats["max_gap"], "s", "warning" if max_relative > .1 else "info")
        row("p95_gap", "P95 间隔", stats["p95_gap"], "s")
        row("p99_gap", "P99 间隔", stats["p99_gap"], "s")
        row("jitter_cv", "间隔变异系数", stats["jitter_cv"]*100, "%", "warning" if stats["jitter_cv"] > .01 else "info")
        if dt is not None:
            mismatch = abs(stats["dt_ratio"]-1) > .01
            row("dt_ratio", "记录中位周期 / 当前控制 Ts", stats["dt_ratio"], "倍", "warning" if mismatch else "info")
            if mismatch:
                warnings.append("记录采样周期与当前控制 Ts 相差超过 1%；这可能是遥测抽取、单位或实机周期差异，不能直接视为控制器周期已改变。")
        if bw is not None:
            ratio = _ratio(fs, bw, "采样/带宽比")
            at_five = ratio < 5 or math.isclose(ratio, 5, rel_tol=1e-12, abs_tol=1e-12)
            below_ten = ratio < 10 and not math.isclose(ratio, 10, rel_tol=1e-12, abs_tol=1e-12)
            risk = "high" if at_five else "attention" if below_ten else "screening_ok"
            stats.update(samples_per_bandwidth=ratio, sampling_risk=risk)
            row("samples_per_bandwidth", "采样频率 / 声明带宽", ratio, "倍", "error" if at_five else "warning" if below_ten else "info")
            warnings.append("采样/带宽比仅作工程筛查：≤5 高风险，应先修正采样或带宽设置再调参，但不能仅凭此断言不稳定；5～10 需关注。达到 10 也不保证稳定，需考虑时延、离散实现和对象动态。")
        if irregular:
            stats["spectrum_reason"] = "非等间隔时间轴，未重采样，频谱与相关峰不计算。"
            warnings.append(stats["spectrum_reason"])
        elif n < 32:
            stats["spectrum_reason"] = "少于 32 点，未给出频谱与相关峰。"
        else:
            _cancel(cancel_event)
            spectrum = _spectrum(ys, fs)
            if spectrum is None:
                stats["spectrum_reason"] = "输出缺少可分辨变化，未给出频谱峰。"
            else:
                stats.update(spectrum)
                stats.update(spectrum_available=True, spectrum_reason="原始等间隔样本，去均值后使用 Hann 窗；未插值。")
                row("dominant_frequency_hz", "输出主谱峰（含对象动态）", spectrum["dominant_frequency_hz"], "Hz")
                high = spectrum["high_frequency_energy_ratio"]
                row("high_frequency_energy_ratio", "上沿频带能量（0.8～1 倍 Nyquist）", high*100, "%", "warning" if high >= .1 else "info")
                warnings.append("靠近 Nyquist 的能量仅是高频风险线索，不能证明混叠；已混叠成分也可能出现在低频。")
            if us is not None:
                scale_u, scale_y = float(np.max(np.abs(us))), float(np.max(np.abs(ys)))
                ua, ya = us/(scale_u or 1.), ys/(scale_y or 1.)
                ua, ya = ua-float(np.mean(ua)), ya-float(np.mean(ya))
                norms = float(np.linalg.norm(ua)*np.linalg.norm(ya))
                if norms > 1e-12 and np.ptp(ua) > 1e-12 and np.ptp(ya) > 1e-12:
                    _cancel(cancel_event)
                    corr = signal.correlate(ya, ua, mode="full", method="fft")/norms
                    maxlag = min(n//4, 10000)
                    center = n-1
                    section = corr[center-maxlag:center+maxlag+1]
                    k = int(np.argmax(np.abs(section)))
                    lag = k-maxlag
                    stats.update(correlation_available=True, correlation_peak_lag_s=float(lag/fs),
                                 correlation_peak=float(np.clip(section[k], -1., 1.)),
                                 correlation_search_lag_s=float(maxlag/fs))
                    row("correlation_peak_lag_s", "u/y 相关峰位置（正值表示 y 较晚）", stats["correlation_peak_lag_s"], "s")
                    warnings.append("u/y 相关峰包含对象动态、参考与闭环反馈的共同影响，不是通信时延估计，也不能直接当纯滞后用于整定。")
    missing = stats["sequence_missing_count"]
    if stats["sequence_available"]:
        row("sequence_missing_count", "本记录窗口缺失序号", "未知（存在倒序/重启）" if missing is None else missing, "帧", "warning" if missing is None or missing else "info")
        row("sequence_duplicate_count", "本记录窗口重复序号", stats["sequence_duplicate_count"], "帧", "warning" if stats["sequence_duplicate_count"] else "info")
        row("sequence_out_of_order_count", "本记录窗口序号倒退", stats["sequence_out_of_order_count"], "次", "warning" if stats["sequence_out_of_order_count"] else "info")
        row("sequence_wrap_count", "本记录窗口 uint32 序号回绕", stats["sequence_wrap_count"], "次")
    else:
        row("sequence_missing_count", "本记录窗口丢帧", "未知：未提供真实设备序号")
        warnings.append("没有真实设备序号，不能从时间间隔或接收行数证明零丢帧。若 CSV 序号由接收端生成，也不能用于判断设备丢帧。")
    for key, label in (("sequence_gaps", "来源会话缺失序号"), ("crc_errors", "来源会话 CRC 错误"),
                       ("malformed", "来源会话格式错误"), ("out_of_order", "来源会话倒序拒收"),
                       ("buffer_overflow", "来源会话缓冲溢出"), ("queue_dropped", "来源会话队列丢弃")):
        if key in counters:
            row("transport_"+key, label+"（不是本窗口计数）", counters[key], "次", "warning" if counters[key] else "info")
    if counters:
        warnings.append("来源传输计数可能覆盖整场采集；与本记录窗口序号统计分开显示，绝不相加。")
    _cancel(cancel_event)
    return AcquisitionHealth(stats, warnings, rows,
        "从原始 t/u/y/r 和可选设备序号做时序体检。所有间隔、相关峰位置以秒计，频率以 Hz 计。"
        "非等间隔记录保留原样；缺失依据显示未知。频谱和相关是观测线索，不给稳定性或通信时延结论。")
