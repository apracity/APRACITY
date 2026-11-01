"""Applied causal filtering and its separate steady-state frequency response."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import signal

from controllab.core.data_analysis import process_signal
from controllab.core.fourier_lab import MAX_SAMPLES


@dataclass
class FilterExperiment:
    t: np.ndarray
    input: np.ndarray
    output: np.ndarray
    frequencies: np.ndarray
    input_amplitude: np.ndarray
    output_amplitude: np.ndarray
    response_frequencies: np.ndarray
    response: np.ndarray
    sample_rate: float
    kind: str
    frequency: float | None
    quality: float | None
    info: str
    sos: np.ndarray | None = None
    b: np.ndarray | None = None
    a: np.ndarray | None = None


def _samples(t, values):
    try:
        if np.iscomplexobj(t) or np.iscomplexobj(values):
            raise ValueError
        times, samples = np.asarray(t, dtype=float), np.asarray(values, dtype=float)
    except (TypeError, ValueError):
        raise ValueError("时间与信号须为有限实数序列。") from None
    if (times.ndim != 1 or samples.ndim != 1 or len(times) != len(samples)
            or not 5 <= len(times) <= MAX_SAMPLES):
        raise ValueError(f"时间与信号须一一对应，包含 5～{MAX_SAMPLES} 个采样点。")
    if not np.all(np.isfinite(times)) or not np.all(np.isfinite(samples)):
        raise ValueError("时间与信号不能包含 NaN 或无穷大。")
    if np.max(np.abs(times)) > 1e100 or np.max(np.abs(samples)) > 1e100:
        raise ValueError("数据数量级过大，请先换算单位。")
    times = times-times[0]
    steps = np.diff(times)
    dt = float(times[-1]/(len(times)-1))
    # Match process_signal's uniform-grid criterion so this teaching view never
    # silently substitutes interpolated samples for the supplied record.
    if (dt <= 0 or not np.isfinite(dt) or np.any(steps <= 0)
            or np.max(np.abs(steps-dt)) > max(dt*1e-4, 1e-12)):
        raise ValueError("滤波实验需要等间隔采样；请检查时间戳并先重采样。")
    return times, samples.copy()


def response_at(result: FilterExperiment, frequencies):
    """Evaluate the applied coefficients at frequencies in Hz, including DC/Nyquist.

    This is the steady-state response. Multiplying a finite record's FFT by it
    does not reproduce the causal filter's startup initial conditions.
    """
    try:
        if np.iscomplexobj(frequencies):
            raise ValueError
        values = np.asarray(frequencies, dtype=float)
    except (TypeError, ValueError):
        raise ValueError("探测频率须为有限实数。") from None
    if (values.ndim > 1 or not np.all(np.isfinite(values))
            or np.any(values < 0) or np.any(values > result.sample_rate/2)):
        raise ValueError(f"探测频率须在 0～{result.sample_rate/2:.6g} Hz 之间。")
    flat = values.reshape(-1)
    if result.kind == "bypass":
        response = np.ones(len(flat), dtype=complex)
    elif result.kind == "lowpass":
        _, response = signal.sosfreqz(result.sos, worN=flat, fs=result.sample_rate)
    elif result.kind == "notch":
        _, response = signal.freqz(result.b, result.a, worN=flat, fs=result.sample_rate)
    else:
        raise ValueError("未知滤波器；请选择旁路、低通或陷波。")
    return np.asarray(response).reshape(values.shape)


def filter_experiment(t, values, kind="lowpass", frequency=3., quality=10.):
    """Filter an immutable input snapshot; use actual output samples for its FFT."""
    if not isinstance(kind, str) or kind not in ("bypass", "lowpass", "notch"):
        raise ValueError("未知滤波器；请选择旁路、低通或陷波。")
    times, samples = _samples(t, values)
    if kind != "bypass":
        if (isinstance(frequency, (bool, np.bool_))
                or not isinstance(frequency, (int, float, np.integer, np.floating))
                or not np.isfinite(frequency)):
            raise ValueError("滤波频率须为有限实数。")
        frequency = float(frequency)
    if kind == "notch":
        if (isinstance(quality, (bool, np.bool_))
                or not isinstance(quality, (int, float, np.integer, np.floating))
                or not np.isfinite(quality) or quality <= 0):
            raise ValueError("陷波 Q 须为有限正数。")
        quality = float(quality)
        rate = (len(times)-1)/float(times[-1])
        # iirnotch's tangent construction becomes unstable past this bandwidth.
        # Include a few rounding steps so nominal equality cannot pass merely
        # because a decimal timestamp produces fs=100.00000000000001.
        minimum_q = 2*frequency/rate
        if quality <= minimum_q*(1+8*np.finfo(float).eps):
            raise ValueError(f"陷波带宽 f₀/Q 必须严格小于采样率一半；请把 Q 增大到 {minimum_q:.6g} 以上。")
    algorithm = {"bypass": "raw", "lowpass": "butterworth", "notch": "notch"}[kind]
    params = ({"cutoff": frequency} if kind == "lowpass" else
              {"center": frequency, "quality": quality} if kind == "notch" else {})
    analysis = process_signal(times, samples, algorithm, params)
    if kind == "notch" and np.any(abs(np.roots(analysis.stats["a"])) >= 1):
        raise ValueError("陷波系数已接近数值稳定边界；请增大 Q 或降低中心频率。")
    sample_rate = float(analysis.stats["sample_rate"])
    applied_frequency = None if kind == "bypass" else float(frequency)
    # Preserve the grid endpoints while including an exact narrow notch center.
    grid = np.linspace(0., sample_rate/2, 513)
    if applied_frequency is not None:
        nearest = min(511, max(1, int(np.argmin(abs(grid-applied_frequency)))))
        grid[nearest] = applied_frequency
        grid.sort()
    result = FilterExperiment(
        t=times, input=samples, output=np.asarray(analysis.processed),
        frequencies=np.asarray(analysis.frequencies),
        input_amplitude=np.asarray(analysis.raw_spectrum),
        output_amplitude=np.asarray(analysis.processed_spectrum),
        response_frequencies=grid, response=np.empty(0, dtype=complex),
        sample_rate=sample_rate, kind=kind, frequency=applied_frequency,
        quality=float(quality) if kind == "notch" else None,
        info=analysis.info,
        sos=np.asarray(analysis.stats["sos"]) if kind == "lowpass" else None,
        b=np.asarray(analysis.stats["b"]) if kind == "notch" else None,
        a=np.asarray(analysis.stats["a"]) if kind == "notch" else None)
    result.response = response_at(result, grid)
    return result
