"""Finite-record amplitude, noise power and time-frequency views in SI units."""
from __future__ import annotations

import math
import numpy as np
from scipy import signal
from controllab.core.fourier_lab import decompose


def analyze_spectrum(t, values, *, window="hann", segment=128, remove_mean=False):
    if window not in ("hann", "boxcar"):
        raise ValueError("窗函数请选择 Hann 或矩形窗。")
    if isinstance(segment, bool) or not isinstance(segment, (int, np.integer)) or segment < 4:
        raise ValueError("分段长度须为不小于 4 的整数。")
    if type(remove_mean) is not bool:
        raise ValueError("去均值须为布尔值。")
    s = decompose(t, values)
    fs, raw = s["sample_rate"], s["signal"]
    n = len(raw)
    if np.max(abs(raw)) > 1e100:
        raise ValueError("数据数量级过大，请先换算单位。")
    constant = bool(np.all(raw == raw[0]))
    mean = float(raw[0]) if constant else float(np.mean(raw))
    centered = (np.zeros_like(raw) if constant else raw-mean) if remove_mean else raw.copy()
    weights = signal.get_window(window, n, fftbins=True)
    coeff = np.fft.rfft(centered*weights)/float(np.sum(weights))
    amplitude = abs(coeff)*2
    amplitude[0] /= 2
    if n % 2 == 0:
        amplitude[-1] /= 2
    length = min(int(segment), n)
    overlap = length//2
    f, psd = signal.welch(centered, fs=fs, window=window, nperseg=length,
                          noverlap=overlap, detrend=False, scaling="density")
    tf, tt, power = signal.spectrogram(centered, fs=fs, window=window, nperseg=length,
                                      noverlap=overlap, detrend=False, scaling="density", mode="psd")
    # A view is bounded independently of acquisition duration. Average blocks,
    # preserving PSD units rather than interpreting image pixels as new data.
    if power.shape[1] > 600:
        edges = np.linspace(0, power.shape[1], 601).astype(int)
        power = np.column_stack([np.mean(power[:, a:b], axis=1) for a, b in zip(edges, edges[1:])])
        tt = np.array([np.mean(tt[a:b]) for a, b in zip(edges, edges[1:])])
    return dict(t=s["t"], raw=raw, displayed=centered, frequency=s["frequency"],
                amplitude=amplitude, rectangular_amplitude=s["amplitude"], psd_frequency=f, psd=psd, time_frequency=tf,
                time_centers=tt, time_power=power, fs=fs, segment=length,
                frequency_resolution=fs/length, window=window, remove_mean=remove_mean,
                mean=mean, standard_deviation=0. if constant else float(np.std(raw)), constant=constant,
                psd_integral=float(np.sum(psd)*(fs/length)))


def band_power(result, low, high):
    low, high = float(low), float(high)
    if not (math.isfinite(low) and math.isfinite(high) and 0 <= low <= high <= result["fs"]/2):
        raise ValueError("频带须满足 0 ≤ 下限 ≤ 上限 ≤ Nyquist。")
    f = result["psd_frequency"]
    chosen = (f >= low) & (f <= high)
    return float(np.sum(result["psd"][chosen])*(result["fs"]/result["segment"]))
