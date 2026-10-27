"""Fourier experiments. Real spectra use cosine amplitudes; paths use complex DFT coefficients."""
from __future__ import annotations

from dataclasses import dataclass
import math
import numpy as np


MAX_SAMPLES = 150_000


@dataclass(frozen=True)
class Component:
    frequency: float
    amplitude: float
    phase: float = 0.0  # degrees, in A*cos(2*pi*f*t + phase)


def synthesize(components, sample_rate=100.0, duration=2.0):
    sample_rate, duration = float(sample_rate), float(duration)
    if not (math.isfinite(sample_rate) and .01 <= sample_rate <= 1e6 and
            math.isfinite(duration) and .000004 <= duration <= 3600):
        raise ValueError("采样率须为 0.01～1000000 Hz，时长须为 0.000004～3600 s。")
    count_float = sample_rate * duration
    if not math.isfinite(count_float) or not 4 <= count_float <= MAX_SAMPLES:
        raise ValueError(f"采样点数须在 4～{MAX_SAMPLES} 之间。")
    components = tuple(components)
    if not 1 <= len(components) <= 32:
        raise ValueError("请设置 1～32 个分量。")
    t = np.arange(int(round(count_float)), dtype=float) / sample_rate
    waves = []
    for c in components:
        if not all(math.isfinite(float(v)) for v in (c.frequency, c.amplitude, c.phase)):
            raise ValueError("频率、幅值、相位必须是有限数值。")
        if not 0 <= c.frequency <= 100_000 or not 0 <= c.amplitude <= 1e6 or abs(c.phase) > 1e9:
            raise ValueError("频率须为 0～100000 Hz，幅值为 0～1000000，相位绝对值不超过 10⁹°。")
        waves.append(c.amplitude * np.cos(2*np.pi*c.frequency*t + np.deg2rad(c.phase)))
    return t, np.sum(waves, axis=0), waves


def preset_components(name):
    if name == "正弦":
        return [Component(1, 1, -90)]
    if name == "方波":
        return [Component(n, 4/(np.pi*n), -90) for n in range(1, 16, 2)]
    if name == "三角波":
        return [Component(n, 8/(np.pi**2*n*n), -90 if i % 2 == 0 else 90)
                for i, n in enumerate(range(1, 16, 2))]
    if name == "锯齿波":
        return [Component(n, 2/(np.pi*n), -90 if n % 2 else 90) for n in range(1, 13)]
    raise ValueError("未知波形预设。")


def alias_frequency(frequency, sample_rate):
    if not math.isfinite(frequency) or not math.isfinite(sample_rate) or sample_rate <= 0:
        raise ValueError("频率须有限，采样率须为有限正数。")
    return (frequency + sample_rate/2) % sample_rate - sample_rate/2


def decompose(t, values):
    t, values = np.asarray(t, dtype=float), np.asarray(values, dtype=float)
    if t.ndim != 1 or values.ndim != 1 or len(t) != len(values) or not 4 <= len(t) <= MAX_SAMPLES:
        raise ValueError(f"时间与信号须一一对应，包含 4～{MAX_SAMPLES} 点。")
    if not np.all(np.isfinite(t)) or not np.all(np.isfinite(values)):
        raise ValueError("数据包含非有限数值。")
    steps = np.diff(t)
    dt = float(np.mean(steps))
    # Do not quietly treat an irregular device clock as uniform samples.
    if dt <= 0 or np.any(steps <= 0) or not np.allclose(steps, dt, rtol=1e-4, atol=dt*1e-6):
        raise ValueError("本实验需要等间隔采样；请先检查时间戳并重采样。")
    n = len(values)
    coeff = np.fft.rfft(values) / n
    if np.all(values == values[0]):
        # A constant record has exactly one DC component. Do not display FFT
        # roundoff as sensor noise after removing its mean.
        coeff[:] = 0
        coeff[0] = values[0]
    amplitude = np.abs(coeff)
    amplitude[1:] *= 2
    if n % 2 == 0:
        amplitude[-1] /= 2  # Nyquist has no separate negative-frequency partner.
    return {"t": t-t[0], "signal": values.copy(), "coeff": coeff,
            "frequency": np.fft.rfftfreq(n, dt), "amplitude": amplitude,
            "phase": np.rad2deg(np.angle(coeff)), "sample_rate": 1/dt,
            "resolution": 1/(n*dt), "order": np.argsort(-amplitude[1:], kind="stable")+1}


def reconstruct(spectrum, count, keep_mean=True):
    if isinstance(count, bool) or int(count) != count or not 0 <= count <= len(spectrum["order"]):
        raise ValueError("保留分量数超出范围。")
    mask = np.zeros(len(spectrum["coeff"]), dtype=bool)
    mask[0] = bool(keep_mean)
    mask[spectrum["order"][:int(count)]] = True
    coeff = np.where(mask, spectrum["coeff"], 0)
    return np.fft.irfft(coeff*len(spectrum["signal"]), n=len(spectrum["signal"])), mask


def reconstruct_band(spectrum, low, high, keep_mean=True):
    """Offline rectangular frequency mask, not a causal device filter."""
    low, high = float(low), float(high)
    nyquist = spectrum["sample_rate"] / 2
    if not (math.isfinite(low) and math.isfinite(high) and 0 <= low <= high <= nyquist*(1+1e-12)):
        raise ValueError(f"保留频段须满足 0 ≤ 下限 ≤ 上限 ≤ {nyquist:.6g} Hz。")
    f = spectrum["frequency"]
    mask = (f >= low) & (f <= high)
    mask[0] = bool(keep_mean)  # mean is an independent, explicit choice
    coeff = np.where(mask, spectrum["coeff"], 0)
    return np.fft.irfft(coeff*len(spectrum["signal"]), n=len(spectrum["signal"])), mask


def resample_path(points, count=512):
    z = np.asarray(points, dtype=complex)
    if z.ndim != 1 or not 3 <= len(z) <= 20000 or not np.all(np.isfinite(z)):
        raise ValueError("请画出至少三个点；坐标必须有限。")
    if isinstance(count, bool) or int(count) != count or not 8 <= count <= 4096:
        raise ValueError("描边采样点数须在 8～4096 之间。")
    z = z[np.r_[True, np.abs(np.diff(z)) > 1e-12]]
    if len(z) < 3:
        raise ValueError("轨迹太短，请重新绘制。")
    if abs(z[-1]-z[0]) > 1e-12:
        z = np.r_[z, z[0]]
    lengths = np.r_[0, np.cumsum(np.abs(np.diff(z))) ]
    if lengths[-1] < 1e-10:
        raise ValueError("轨迹太短，请重新绘制。")
    s = np.arange(count)*lengths[-1]/count
    return np.interp(s, lengths, z.real) + 1j*np.interp(s, lengths, z.imag)


def path_spectrum(points, count=512):
    z = resample_path(points, count)
    coeff = np.fft.fft(z) / len(z)
    freq = np.rint(np.fft.fftfreq(len(z), 1/len(z))).astype(int)
    order = np.argsort(-np.abs(coeff[1:]), kind="stable")+1
    return {"points": z, "coeff": coeff, "frequency": freq, "order": order}


def path_vectors(spectrum, count, phase):
    if isinstance(count, bool) or int(count) != count or not 0 <= count <= len(spectrum["order"]):
        raise ValueError("旋转圆数量超出范围。")
    indices = spectrum["order"][:int(count)]
    phase = np.asarray(phase, dtype=float)
    if not np.all(np.isfinite(phase)):
        raise ValueError("旋转进度须为有限数值。")
    return spectrum["coeff"][indices]*np.exp(2j*np.pi*phase[..., None]*spectrum["frequency"][indices])


def path_reconstruct(spectrum, count, phase):
    return spectrum["coeff"][0] + np.sum(path_vectors(spectrum, count, phase), axis=-1)


def preset_path(name):
    a = np.linspace(0, 2*np.pi, 513)
    if name == "圆":
        return np.exp(1j*a)
    if name == "心形":
        return (16*np.sin(a)**3 + 1j*(13*np.cos(a)-5*np.cos(2*a)-2*np.cos(3*a)-np.cos(4*a)))/18
    if name == "星形":
        a = np.arange(11)*np.pi/5 + np.pi/2
        return np.where(np.arange(11) % 2, .42, 1)*np.exp(1j*a)
    if name == "方形":
        return np.array([-1-1j, 1-1j, 1+1j, -1+1j, -1-1j])*.75
    raise ValueError("未知轨迹预设。")
