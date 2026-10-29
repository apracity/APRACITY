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


def reconstruct_selected(spectrum, indices, keep_mean=True):
    """Reconstruct conjugate pairs of explicitly selected real-DFT bins."""
    indices = tuple(indices)
    last = len(spectrum["coeff"])-1
    if any(isinstance(k, (bool, np.bool_)) or not isinstance(k, (int, np.integer)) or not 0 <= k <= last
           for k in indices):
        raise ValueError("请选择当前记录中的有效整数频率格点。")
    mask = np.zeros(last+1, dtype=bool)
    mask[list(indices)] = True
    mask[0] = bool(keep_mean)
    coeff = np.where(mask, spectrum["coeff"], 0)
    return np.fft.irfft(coeff*len(spectrum["signal"]), n=len(spectrum["signal"])), mask


def ranked_reconstruction(spectrum, count, keep_mean=True):
    """Add the strongest orthogonal real-DFT components, measured by energy.

    ``explained_energy`` is the fraction of the record's *varying* (non-DC)
    mean-square energy retained. Removing the mean is an explicit change of
    origin, so both the residual and its RMS then use the centered record.
    This is a decomposition of one finite record, not a claim of denoising or
    a model of an underlying continuous physical signal.
    """
    n = len(spectrum["signal"])
    coeff = spectrum["coeff"]
    last = len(coeff)-1
    if (isinstance(count, (bool, np.bool_)) or not isinstance(count, (int, np.integer))
            or not 0 <= count <= last):
        raise ValueError("叠加分量数须为当前记录允许范围内的整数。")
    energy = 2*np.abs(coeff)**2
    energy[0] /= 2
    if n % 2 == 0:
        energy[-1] /= 2
    order = np.argsort(-energy[1:], kind="stable")+1
    indices = order[:int(count)].copy()
    reconstructed, mask = reconstruct_selected(spectrum, indices, keep_mean)
    target = spectrum["signal"].copy()
    if not keep_mean:
        target -= coeff[0].real
    residual = target-reconstructed
    ac_energy = float(np.sum(energy[1:]))
    captured_energy = ac_energy if int(count) == last else float(np.sum(energy[indices]))
    # A constant has no varying part left to explain, including count == 0.
    fraction = min(1., max(0., captured_energy/ac_energy)) if ac_energy > 0 else 1.
    return {"order": order, "indices": indices, "energy": energy, "mask": mask,
            "reconstructed": reconstructed, "residual": residual,
            "rms": float(np.sqrt(np.mean(residual**2))), "explained_energy": fraction,
            "ac_energy": ac_energy, "captured_energy": captured_energy}


def frequency_probe(spectrum, index, remove_mean=False):
    """Show the DFT inner product as winding samples, then reconstruct one bin.

    Kernels use n/N exactly, matching the FFT's uniform sampling grid. The
    one-sided amplitude doubles conjugate partners except DC and Nyquist.
    """
    last = len(spectrum["coeff"])-1
    if isinstance(index, (bool, np.bool_)) or not isinstance(index, (int, np.integer)) or not 0 <= index <= last:
        raise ValueError("探测频率必须对应当前记录的整数格点。")
    n = len(spectrum["signal"])
    angle = 2*np.pi*index*np.arange(n)/n
    values = spectrum["signal"].copy()
    coefficient = spectrum["coeff"][index]
    if remove_mean:
        values -= spectrum["coeff"][0].real
        if index == 0:
            coefficient = 0j
    factor = 1 if index == 0 or (n % 2 == 0 and index == n//2) else 2
    reference_cos, reference_sin = np.cos(angle), np.sin(angle)
    if factor == 1:
        # At DC / even Nyquist the sine samples are identically zero. Their
        # continuous-time phase cannot be recovered from this sampled record.
        reference_cos = np.ones(n) if index == 0 else np.where(np.arange(n) % 2, -1., 1.)
        reference_sin = np.zeros(n)
    product_cos, product_sin = values*reference_cos, values*reference_sin
    # Use these same products for the winding and its running mean. Otherwise
    # exp(-i*pi*n) roundoff could show a nonzero sine mean beside a zero sine
    # reference at Nyquist, contradicting the displayed sample multiplication.
    wound = product_cos-1j*product_sin
    prefix_mean = np.cumsum(wound)/np.arange(1, n+1)
    # Use the exact same final coefficient as the FFT (including constant-data
    # roundoff handling). Intermediate means still represent the partial record.
    prefix_mean[-1] = coefficient
    amplitude = factor*abs(coefficient)
    phase = float(np.angle(coefficient))
    wave = amplitude*np.cos(angle+phase)
    return {"index": int(index), "frequency": float(spectrum["frequency"][index]),
            "signal": values, "wound": wound, "prefix_mean": prefix_mean,
            "coefficient": coefficient, "amplitude": float(amplitude), "phase": phase,
            "factor": factor, "wave": wave, "angle": angle+phase,
            "reference_cos": reference_cos, "reference_sin": reference_sin,
            "product_cos": product_cos, "product_sin": product_sin,
            "prefix_cos": prefix_mean.real.copy(), "prefix_sin": -prefix_mean.imag.copy(),
            "cosine_weight": float(factor*coefficient.real),
            "sine_weight": float(-factor*coefficient.imag)}


def projection_frame(spectrum, index, sample, selected=(), remove_mean=False):
    """Numeric frame behind the visible circle -> projection -> sample mapping.

    The teaching circle uses x=A*sin(theta), vertical=A*cos(theta), with
    clockwise angle measured from the top. All times use the FFT sampling grid.
    """
    n, last = len(spectrum["signal"]), len(spectrum["coeff"])-1
    selected = tuple(selected)
    if any(isinstance(k, (bool, np.bool_)) or not isinstance(k, (int, np.integer)) or not 0 <= k <= last
           for k in (index, *selected)):
        raise ValueError("请选择有效的整数频率格点。")
    if isinstance(sample, (bool, np.bool_)) or not isinstance(sample, (int, np.integer)) or not 0 <= sample < n:
        raise ValueError("请选择当前记录中的有效采样点。")
    def component(k):
        coeff = 0j if k == 0 and remove_mean else spectrum["coeff"][k]
        factor = 1 if k == 0 or (n % 2 == 0 and k == n//2) else 2
        amplitude = float(factor*abs(coeff))
        phase = float(np.angle(coeff))
        theta = 2*np.pi*k*sample/n+phase
        return amplitude, phase, theta, float(amplitude*np.cos(theta))
    amplitude, phase, theta, value = component(index)
    mean = 0. if remove_mean else float(spectrum["coeff"][0].real)
    terms = [(int(k), component(k)[3]) for k in sorted(set(selected)) if k != 0]
    return {"sample": int(sample), "t": float(sample/spectrum["sample_rate"]),
            "frequency": float(spectrum["frequency"][index]), "amplitude": amplitude,
            "phase": phase, "theta": float(theta), "auxiliary": float(amplitude*np.sin(theta)),
            "value": value, "mean": mean, "terms": terms,
            "sum": mean+sum(v for _, v in terms), "raw": float(spectrum["signal"][sample])}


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
