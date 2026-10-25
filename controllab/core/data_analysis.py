"""Small, inspectable signal experiments; no truth is inferred from the input.

SciPy API references (verified against installed SciPy 1.11.4):
https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.butter.html
https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.sosfilt.html
https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.iirnotch.html
https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.savgol_filter.html
https://numpy.org/doc/stable/reference/generated/numpy.fft.rfft.html
"""

from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
from scipy import signal
from scipy.ndimage import median_filter


ALGORITHMS = {
    "raw": "原始数据",
    "moving_average": "滑动平均",
    "median": "中值去尖峰",
    "lowpass": "一阶低通",
    "butterworth": "二阶巴特沃斯低通",
    "notch": "陷波去周期干扰",
    "savgol": "局部多项式平滑",
    "kalman": "一维卡尔曼估计",
    "detrend": "去除慢变趋势",
}

DEFAULT_PARAMS = {
    "window": 11,
    "cutoff": 5.0,
    "center": 50.0,
    "quality": 20.0,
    "polyorder": 2,
    "q": 0.001,
    "r": 0.1,
    "degree": 1,
}

PARAMETER_KEYS = {
    "raw": (), "moving_average": ("window",), "median": ("window",),
    "lowpass": ("cutoff",), "butterworth": ("cutoff",),
    "notch": ("center", "quality"), "savgol": ("window", "polyorder"),
    "kalman": ("q", "r"), "detrend": ("degree",),
}


@dataclass
class AnalysisResult:
    processed: list
    frequencies: list
    raw_spectrum: list
    processed_spectrum: list
    stats: dict
    info: str


def _array(value, name):
    raw = np.asarray(value)
    if np.iscomplexobj(raw):
        raise ValueError(f"{name} 必须是一维实数序列，不能包含复数。")
    try:
        result = np.asarray(value, dtype=float)
    except (ValueError, TypeError):
        raise ValueError(f"{name} 含空值或非数值。") from None
    if result.ndim != 1:
        raise ValueError(f"{name} 必须是一维序列。")
    if not np.all(np.isfinite(result)):
        raise ValueError(f"{name} 不能包含 NaN 或无穷大。")
    if result.size and np.max(np.abs(result)) > 1e100:
        raise ValueError(f"{name} 的数量级过大，请先换算为适合的单位。")
    return result


def _number(params, key, minimum, maximum, *, integer=False):
    value = params[key]
    if isinstance(value, (bool, str)) or not isinstance(value, (int, float, np.number)):
        raise ValueError(f"{key} 必须是数值。")
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"{key} 应在 {minimum:g}～{maximum:g} 之间。")
    if integer and number != math.floor(number):
        raise ValueError(f"{key} 必须是整数。")
    return int(number) if integer else number


def _amplitude(values):
    """Rectangular-window, single-sided amplitude; DC/Nyquist are not doubled."""
    n = len(values)
    amplitudes = np.abs(np.fft.rfft(values)) / n
    if n % 2 == 0:
        amplitudes[1:-1] *= 2
    else:
        amplitudes[1:] *= 2
    return amplitudes


def process_signal(t, y, algorithm, params=None, truth=None):
    """Return processed samples at the original timestamps plus an amplitude FFT.

    Uniform-grid algorithms interpolate irregular data to an equally spaced grid
    of the same count, then interpolate the result back. This is approximation,
    not a reconstruction of information missing between the measurements.
    """
    times, values = _array(t, "时间"), _array(y, "信号")
    n = len(times)
    if n != len(values) or not 5 <= n <= 150000:
        raise ValueError("时间与信号长度必须相同，且包含 5～150000 个采样点。")
    differences = np.diff(times)
    if not np.all(np.isfinite(differences)) or np.any(differences <= 0):
        raise ValueError("时间戳必须严格递增，不允许重复或倒序。")
    actual_truth = None
    if truth is not None:
        actual_truth = _array(truth, "参考真值")
        if len(actual_truth) != n:
            raise ValueError("参考真值必须与信号长度相同。")
    if not isinstance(algorithm, str) or algorithm not in ALGORITHMS:
        raise ValueError("请选择有效的数据处理算法。")
    if params is not None and not isinstance(params, dict):
        raise ValueError("算法参数必须是字典。")
    params = {} if params is None else params
    if set(params) - set(DEFAULT_PARAMS):
        raise ValueError("含未知算法参数：" + ", ".join(map(str, set(params) - set(DEFAULT_PARAMS))))
    p = dict(DEFAULT_PARAMS, **params)
    mean_dt = float((times[-1] - times[0]) / (n - 1))
    if not math.isfinite(mean_dt) or mean_dt <= 0:
        raise ValueError("采样时间间隔无效。")
    sample_rate = 1 / mean_dt
    if not math.isfinite(sample_rate):
        raise ValueError("采样时间间隔过小，请检查时间单位。")
    irregular = bool(np.max(np.abs(differences - mean_dt)) > max(mean_dt * 1e-4, 1e-12))
    uniform_times = np.linspace(times[0], times[-1], n)
    uniform_values = np.interp(uniform_times, times, values) if irregular else values
    needs_uniform = algorithm in ("median", "butterworth", "notch", "savgol")
    work = uniform_values if needs_uniform else values
    details = {}

    if algorithm == "raw":
        result = values.copy()
        info = "保留原始样本，不平滑、不改写数据。频谱采用矩形窗，非整周期信号会有频谱泄漏。"
    elif algorithm == "moving_average":
        window = _number(p, "window", 1, min(1001, n), integer=True)
        if window == 1:
            result = work.copy()
        else:
            # Remove the DC offset before accumulation. Constant sensor records
            # stay constant instead of acquiring cumsum cancellation artefacts.
            baseline = work[0]
            cumulative = np.concatenate(([0.0], np.cumsum(work - baseline)))
            end = np.arange(1, n + 1)
            start = np.maximum(0, end - window)
            result = baseline + (cumulative[end] - cumulative[start]) / (end - start)
        info = (f"对最近 {window} 个样本取均值，属于因果处理；开头使用已有样本，不补零。"
                "窗口增大通常更平滑，但会带来更明显的滞后，也可能削弱真实快速变化。"
                + ("非等间隔记录按样本数取窗，窗口的实际时长会变化。" if irregular else ""))
    elif algorithm == "median":
        window = _number(p, "window", 1, min(1001, n), integer=True)
        if window % 2 != 1:
            raise ValueError("中值窗口必须是奇数。")
        result = median_filter(work, size=window, mode="nearest")
        info = (f"取中心附近 {window} 个样本的中值，适合观察孤立尖峰的抑制。"
                "窗口越大，越可能改变窄脉冲。此处为居中离线处理，会使用后续样本；两端复制边界值。")
    elif algorithm == "lowpass":
        cutoff = _number(p, "cutoff", sample_rate * 1e-6, sample_rate * (0.5 - 1e-8))
        result = np.empty(n)
        result[0] = values[0]
        alphas = -np.expm1(-2 * np.pi * cutoff * differences)
        for i in range(1, n):
            result[i] = result[i - 1] + alphas[i - 1] * (values[i] - result[i - 1])
        details["alpha_last"] = float(alphas[-1])
        info = (f"截止频率 {cutoff:g} Hz；a[k]=1−exp(−2πfc·Δt)，输出=(1−a)·上次输出+a·本次测量。"
                "首值取原始首样本，并使用每一步真实时间间隔。截止频率越低，平滑越强、响应越慢。")
    elif algorithm == "butterworth":
        cutoff = _number(p, "cutoff", sample_rate * 1e-6, sample_rate * (0.5 - 1e-8))
        sos = signal.butter(2, cutoff, btype="lowpass", fs=sample_rate, output="sos")
        result, _ = signal.sosfilt(sos, work, zi=signal.sosfilt_zi(sos) * work[0])
        details["sos"] = sos.tolist()
        info = (f"二阶低通，截止频率 {cutoff:g} Hz；采用因果二阶节实现，首状态按首样本的稳态初始化。"
                "降低截止频率可更强地抑制高频，同时增加相位滞后；不是零相位滤波。")
    elif algorithm == "notch":
        center = _number(p, "center", sample_rate * 1e-6, sample_rate * (0.5 - 1e-8))
        quality = _number(p, "quality", 0.1, 1000000)
        b, a = signal.iirnotch(center, quality, fs=sample_rate)
        result, _ = signal.lfilter(b, a, work, zi=signal.lfilter_zi(b, a) * work[0])
        details.update({"b": b.tolist(), "a": a.tolist(), "bandwidth": center / quality})
        info = (f"在 {center:g} Hz 附近挖去一段窄频带，Q={quality:g}，近似带宽 f0/Q={center/quality:.4g} Hz。"
                "Q 越大，带宽越窄，建立过程越慢；中心频率需对准实际干扰。此处为因果处理。")
    elif algorithm == "savgol":
        window = _number(p, "window", 3, min(1001, n), integer=True)
        order = _number(p, "polyorder", 0, min(5, window - 1), integer=True)
        if window % 2 != 1:
            raise ValueError("局部多项式平滑的窗口必须是奇数。")
        result = signal.savgol_filter(work, window, order, mode="interp")
        info = (f"每个 {window} 点窗口内拟合 {order} 次多项式，通常比简单均值更能保留局部形状。"
                "窗口增大更平滑；阶数增加更贴合细节，也可能保留噪声。为居中离线处理，会使用后续样本；端点使用局部多项式拟合值。")
    elif algorithm == "kalman":
        q = _number(p, "q", 0, 1000000)
        r = _number(p, "r", 1e-12, 1000000)
        result = np.empty(n)
        estimate, covariance = float(values[0]), r
        result[0] = estimate
        last_gain = 1.0
        for i in range(1, n):
            predicted_covariance = covariance + q * differences[i - 1]
            last_gain = predicted_covariance / (predicted_covariance + r)
            estimate += last_gain * (values[i] - estimate)
            covariance = (1 - last_gain) * predicted_covariance
            result[i] = estimate
        details.update({"kalman_gain_last": float(last_gain), "covariance_last": float(covariance)})
        info = (f"一维随机游走模型：过程方差率 Q={q:g}，每步预测 P←P+Q·Δt；测量方差 R={r:g}。"
                "Q 增大通常更愿意跟随新测量；R 增大通常更平滑、跟踪更慢。首估计取首样本、初始 P=R。"
                "这是标量示例，不等于完整姿态或运动状态估计器。")
    else:
        degree = _number(p, "degree", 0, 3, integer=True)
        # Normalized coordinates avoid large absolute timestamps degrading the fit.
        normalized_time = 2 * (times - times[0]) / (times[-1] - times[0]) - 1
        coefficients = np.polynomial.polynomial.polyfit(normalized_time, values, degree)
        trend = np.polynomial.polynomial.polyval(normalized_time, coefficients)
        result = values - trend
        details["trend_coefficients_normalized_time"] = coefficients.tolist()
        info = (f"用整段记录最小二乘拟合 {degree} 次趋势，再从原数据减去该趋势；属于离线处理。"
                "0 次去均值，1 次去线性漂移；高阶会同时去掉更多缓慢真实变化。它是去趋势，不是保留原信号含义的通用去噪。")

    if needs_uniform and irregular:
        result = np.interp(times, uniform_times, result)
    if not np.all(np.isfinite(result)):
        raise ValueError("当前参数产生了非有限结果，请检查数据量纲和滤波参数。")
    spectrum_result = np.interp(uniform_times, times, result) if irregular else result
    stats = {
        "count": n, "sample_rate": sample_rate, "irregular": irregular,
        "residual_rms": float(np.sqrt(np.mean((values - result) ** 2))),
        "raw_roughness": float(np.std(np.diff(values))),
        "processed_roughness": float(np.std(np.diff(result))),
        "raw_mean": float(np.mean(values)), "processed_mean": float(np.mean(result)),
        "raw_std": float(np.std(values - values[0])),
        "processed_std": float(np.std(result - result[0])),
        "raw_constant": bool(np.all(values == values[0])),
        "raw_peak": float(np.max(np.abs(values))), "processed_peak": float(np.max(np.abs(result))),
    }
    if stats["raw_constant"]:
        info += (" 整段测量值完全相同：当前记录看不到噪声变化，不能据此证明传感器无噪声。"
                 "请在保留本段记录后做轻微运动对照，核对设备读数更新、量程和发送精度；"
                 "频谱零频处的峰值是直流偏置，不是周期振动。")
    if actual_truth is not None:
        stats["rmse_raw"] = float(np.sqrt(np.mean((values - actual_truth) ** 2)))
        stats["rmse_processed"] = float(np.sqrt(np.mean((result - actual_truth) ** 2)))
    stats.update(details)
    if irregular:
        info += (" 时间戳非等间隔：频谱先线性插值至等间隔网格，频率与幅值仅作近似观察。"
                 + ("当前滤波也在该网格计算，再映射回原始时间戳。" if needs_uniform else ""))
        if np.max(differences) > 5 * mean_dt:
            info += " 记录存在较大时间缺口；插值不能恢复缺口内真实信息。"
    info += " 单边幅度谱保留直流分量；分辨率约为采样率/点数，不代表无限精度的频率测量。"
    return AnalysisResult(result.tolist(), np.fft.rfftfreq(n, mean_dt).tolist(),
                          _amplitude(uniform_values).tolist(), _amplitude(spectrum_result).tolist(),
                          stats, info)


def demo_data():
    rng = np.random.default_rng(20261022)
    t = np.arange(0, 8, 0.005)
    truth = 0.8 * np.sin(2 * np.pi * 0.8 * t) + 0.04 * t + 0.25 * (t >= 4)
    measured = truth + 0.2 * rng.standard_normal(len(t)) + 0.25 * np.sin(2 * np.pi * 50 * t)
    measured[[210, 630, 1040, 1300]] += [1.5, -1.4, 1.8, -1.6]
    return {"t": t.tolist(), "signal": measured.tolist(), "truth": truth.tolist()}
