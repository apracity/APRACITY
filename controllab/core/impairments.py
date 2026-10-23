"""可选的非理想因素模型（纯后端，默认不参与现有仿真）。

这些模型是未来接入仿真、复盘和教学演示的独立构件。它们不会自动修改
``control_core.Config`` 的默认值，也不会被任何现有仿真路径调用；接入前必须在
Config/UI 中显式开启并传入参数。未开启时，现有控制与仿真行为保持不变。

本模块只做离线的数学对象建模：

* :class:`Quantizer`：均匀、有限步长的测量量化；
* :class:`JitterSchedule`：只改变采样时刻的确定性伪随机间隔；
* :class:`SensorFilter`：作用于整个测量值的一阶低通；
* :class:`AntiAliasFilter`：一阶模拟低通的双线性离散等效。

这里的 ``SensorFilter`` 与 ``control_core.PID`` 中的 ``tf`` 不是同一件事：PID 的
``tf`` 只滤波微分通道，而 ``SensorFilter`` 滤波完整的测量信号，不能互相替代。
``AntiAliasFilter`` 面向采样/抽取之前的抗混叠预滤波，也不是通用的测量平滑器。

重要边界：这些是模型，不是诊断器。量化极限环、抖动造成的采样时刻误差或滤波器
造成的幅值衰减是否真的在某个闭环中出现，取决于对象、控制器、采样与扰动。本模块
不检测、不诊断这些现象，也没有经过实机验证；不得把本模块的输出宣称为硬件结论。
"""

from __future__ import annotations

import math
import numbers

import numpy as np


__all__ = ["Quantizer", "JitterSchedule", "SensorFilter", "AntiAliasFilter"]


def _finite_real(value, name):
    """Return a finite float, rejecting booleans and non-real values."""
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{name} 必须是有限数值，不能是布尔值。")
    if not isinstance(value, numbers.Real):
        raise ValueError(f"{name} 必须是有限数值。")
    try:
        result = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError(f"{name} 必须是有限数值。") from exc
    if not math.isfinite(result):
        raise ValueError(f"{name} 必须是有限数值。")
    return result


def _finite_array(values, name):
    """Return a fresh float64 copy, rejecting booleans, complex and non-finite data."""
    if isinstance(values, (bool, np.bool_)):
        raise ValueError(f"{name} 不能是布尔值。")
    if not isinstance(values, np.ndarray):
        # Python 序列里的 bool 与 float 混合时，np.asarray 会静默转成 0.0/1.0；
        # 在类型合并前用 object 视图保留原始元素类型并拒绝。
        try:
            object_view = np.asarray(values, dtype=object)
        except Exception as exc:
            raise ValueError(f"{name} 必须是有限数值数组。") from exc
        if any(isinstance(item, (bool, np.bool_)) for item in object_view.flat):
            raise ValueError(f"{name} 不能包含布尔值。")
    try:
        raw = np.asarray(values)
    except Exception as exc:  # pragma: no cover - NumPy raises several concrete types
        raise ValueError(f"{name} 必须是有限数值数组。") from exc
    if raw.dtype.kind == "b":
        raise ValueError(f"{name} 不能包含布尔值。")
    if raw.dtype.kind not in "iufO":
        raise ValueError(f"{name} 必须是数值数组。")
    if raw.dtype.kind == "O":
        # 对象数组中可能藏着 bool、复数、None 或字符串，逐项走标量校验。
        checked = [_finite_real(item, name) for item in raw.flat]
        result = np.asarray(checked, dtype=float).reshape(raw.shape)
    else:
        result = np.array(raw, dtype=float, copy=True)
    if not np.all(np.isfinite(result)):
        raise ValueError(f"{name} 必须是有限数值数组。")
    return result


class Quantizer:
    """均匀、有限步长、四舍五入到最近电平的量化器。

    约定（``offset`` 为偏置，``step`` 为步长）::

        q = offset + step * round_half_away_from_zero((x - offset) / step)
        e = q - x

    ``round_half_away_from_zero`` 表示恰好落在两个电平中点时向远离零的方向取整，
    因此 ±0.5 个步长会变成 ±1 个步长。返回的误差是**有符号**的“量化值减原始
    值”，不是绝对值；在忽略浮点舍入时 ``|e| <= step / 2``。

    量化极限环的边界：阶梯状量化误差确实可能使闭环维持小振幅的持续振荡，但它是
    否出现、振幅多大、周期多少，取决于控制器、对象、采样/保持和扰动。本类只提供
    量化映射，不检测极限环，也不声称能据此诊断实际系统。
    """

    def __init__(self, step, offset=0.0):
        self.step = _finite_real(step, "step")
        self.offset = _finite_real(offset, "offset")
        if self.step <= 0.0:
            raise ValueError("step 必须是大于 0 的有限数值。")

    def _quantize(self, values):
        with np.errstate(over="ignore", invalid="ignore"):
            scaled = (values - self.offset) / self.step
            levels = np.copysign(np.floor(np.abs(scaled) + 0.5), scaled)
            quantized = self.offset + levels * self.step
        if not np.all(np.isfinite(quantized)):
            raise ValueError("量化结果超出有限数值范围，请减小输入或增大步长。")
        return quantized, quantized - values

    def apply(self, value):
        """量化一个标量，返回 ``(quantized, error)`` 两个 float。"""
        value = _finite_real(value, "value")
        quantized, error = self._quantize(np.asarray(value, dtype=float))
        return float(quantized), float(error)

    def apply_array(self, values):
        """量化数组，返回 ``(quantized, error)`` 两个新数组，输入不会被修改。"""
        values = _finite_array(values, "values")
        return self._quantize(values)


class JitterSchedule:
    """确定性的伪随机采样间隔调度器。

    第 ``k`` 个间隔为::

        dt_k = dt * (1 + u_k),  u_k ~ U(-jitter_fraction, +jitter_fraction)

    其中 ``0 <= jitter_fraction <= 0.5``，所以 ``0.5 * dt <= dt_k <= 1.5 * dt``，
    间隔恒为正。区间端点由均匀分布取得，实际只会落在开区间内。给定 ``seed`` 和
    ``count``，``intervals(count)`` 可重复；每次调用都从同一随机序列的前缀开始，
    因此 ``intervals(10)`` 等于 ``intervals(50)[:10]``。

    **抖动只改变采样时刻，不改变真实对象。** 它不推进对象状态、不改变连续轨迹，
    也不改变控制器参数；它只描述“何时取一个测量值”。把本调度器接入仿真时，必须
    由仿真循环真正按这些时刻采样（或明确记录时间戳），不能把间隔抖动直接乘到对象
    输入上，否则会错误地改变被控对象。

    ``mean_dt`` 和 ``max_relative_jitter`` 是最近一次 ``intervals()`` 样本的统计：
    前者为样本均值，后者为 ``max(|dt_k / dt - 1|)``。尚未生成（或生成了空数组）
    时分别回退到 ``dt`` 和 ``0.0``。随机样本的均值不保证恰好等于 ``dt``。
    """

    MAX_RELATIVE_JITTER = 0.5

    def __init__(self, dt, jitter_fraction=0.0, seed=0):
        self.dt = _finite_real(dt, "dt")
        self.jitter_fraction = _finite_real(jitter_fraction, "jitter_fraction")
        if self.dt <= 0.0:
            raise ValueError("dt 必须是大于 0 的有限数值。")
        if not 0.0 <= self.jitter_fraction <= self.MAX_RELATIVE_JITTER:
            raise ValueError("jitter_fraction 必须在 0～0.5 之间（相对 dt 的比例）。")
        if isinstance(seed, (bool, np.bool_)) or not isinstance(seed, (int, np.integer)):
            raise ValueError("seed 必须是非负整数。")
        self.seed = int(seed)
        if self.seed < 0:
            raise ValueError("seed 必须是非负整数。")
        self._last_intervals = None

    def intervals(self, count):
        """返回长度 ``count`` 的正采样间隔数组；重复调用得到相同序列。"""
        if isinstance(count, (bool, np.bool_)) or not isinstance(count, (int, np.integer)):
            raise ValueError("count 必须是非负整数。")
        count = int(count)
        if count < 0:
            raise ValueError("count 必须是非负整数。")
        if self.jitter_fraction == 0.0:
            result = np.full(count, self.dt, dtype=float)
        else:
            rng = np.random.default_rng(self.seed)
            relative = rng.uniform(-self.jitter_fraction, self.jitter_fraction, size=count)
            with np.errstate(over="ignore", invalid="ignore"):
                result = self.dt * (1.0 + relative)
        if not np.all(np.isfinite(result)) or np.any(result <= 0.0):
            raise ValueError("采样间隔必须是有限正数，请检查 dt 与 jitter_fraction。")
        self._last_intervals = result.copy()
        return result

    @property
    def mean_dt(self):
        """最近一次生成间隔的样本均值；无样本时回退到标称 ``dt``。"""
        if self.jitter_fraction == 0.0:
            return self.dt
        if self._last_intervals is None or self._last_intervals.size == 0:
            return self.dt
        return float(np.mean(self._last_intervals))

    @property
    def max_relative_jitter(self):
        """最近一次生成间隔相对 ``dt`` 的最大绝对偏差（比例，非百分比）。"""
        if self.jitter_fraction == 0.0:
            return 0.0
        if self._last_intervals is None or self._last_intervals.size == 0:
            return 0.0
        return float(np.max(np.abs(self._last_intervals / self.dt - 1.0)))


class SensorFilter:
    """一阶测量低通 ``1 / (tf * s + 1)`` 的后向欧拉离散实现。

    与 PID 的滤波微分不同，这里滤波的是整个测量值 ``y``，用于模拟传感器带宽、
    惯性或数字低通。递推为::

        alpha = tf / (tf + dt)
        y[k] = alpha * y[k-1] + (1 - alpha) * u[k]

    ``tf = 0`` 时 ``alpha = 0``，滤波器严格直通。``reset(value)`` 可把内部状态预置
    为已知测量值；默认从 0 开始，因此从静止开始的阶跃响应是
    ``y[k] = 1 - alpha**(k+1)``。

    ``phase_lag_deg(f)`` 返回连续原型在频率 ``f``（Hz）处的理论相位滞后
    ``atan(2*pi*f*tf)``，单位为度、正值表示输出滞后。它是理论值而非离散滤波器的
    精确相位；在低频与后向欧拉实现吻合，接近 Nyquist 时两者会出现偏差。
    """

    def __init__(self, tf, dt):
        self.tf = _finite_real(tf, "tf")
        self.dt = _finite_real(dt, "dt")
        if self.tf < 0.0:
            raise ValueError("tf 必须是大于等于 0 的有限数值。")
        if self.dt <= 0.0:
            raise ValueError("dt 必须是大于 0 的有限数值。")
        self.alpha = 0.0 if self.tf == 0.0 else self.tf / (self.tf + self.dt)
        self._value = 0.0

    def reset(self, value=0.0):
        """将滤波器内部状态重置为 ``value``（默认 0）。"""
        self._value = _finite_real(value, "value")

    def update(self, y):
        """输入一个测量值，返回滤波后的测量值。"""
        y = _finite_real(y, "y")
        if self.tf == 0.0:
            result = y
        else:
            result = self.alpha * self._value + (1.0 - self.alpha) * y
        if not math.isfinite(result):
            raise ValueError("滤波结果超出有限数值范围。")
        self._value = result
        return result

    def phase_lag_deg(self, frequency):
        """连续原型的理论相位滞后（度）；``frequency`` 单位为 Hz。"""
        frequency = _finite_real(frequency, "frequency")
        if frequency < 0.0:
            raise ValueError("frequency 必须是非负有限数值。")
        if self.tf == 0.0:
            return 0.0
        return math.degrees(math.atan(2.0 * math.pi * frequency * self.tf))


class AntiAliasFilter:
    """一阶模拟低通的双线性（Tustin）离散等效，带截止频率预畸变。

    连续原型为 ``H(s) = wc / (s + wc)``，``wc = 2*pi*cutoff_hz``。双线性变换
    ``s = (2/dt) * (1 - z^-1) / (1 + z^-1)`` 存在频率畸变（模拟频率越高，映射到
    的数字频率相对越低），因此这里用 ``K = tan(pi * cutoff_hz * dt)`` 预畸变，
    使数字滤波器在 ``cutoff_hz`` 处保持 -3 dB。系数与递推为::

        K = tan(pi * cutoff_hz * dt)
        b = K / (1 + K)
        a = (1 - K) / (1 + K)
        y[k] = a * y[k-1] + b * (u[k] + u[k-1])

    ``cutoff_hz`` 必须严格小于 Nyquist 频率 ``0.5 / dt``。``reset(value)`` 同时
    预置输入和输出状态，默认从 0 开始。

    ``attenuation_db(f)`` 给出该**离散**滤波器在 ``f``（Hz，0 <= f <= Nyquist）
    处的精确幅频衰减，单位为 dB；0 dB 表示不衰减，负值越小表示衰减越强。
    截止处为 -3.01 dB，Nyquist 处为 ``-inf``；这是双线性一阶低通在 Nyquist 的
    固有零点。它适用于采样/抽取前的抗混叠分析，不能替代对真实硬件的测量。
    """

    def __init__(self, cutoff_hz, dt):
        self.cutoff_hz = _finite_real(cutoff_hz, "cutoff_hz")
        self.dt = _finite_real(dt, "dt")
        if self.cutoff_hz <= 0.0:
            raise ValueError("cutoff_hz 必须是大于 0 的有限数值。")
        if self.dt <= 0.0:
            raise ValueError("dt 必须是大于 0 的有限数值。")
        self.nyquist_hz = 0.5 / self.dt
        if self.cutoff_hz >= self.nyquist_hz:
            raise ValueError("cutoff_hz 必须严格小于 Nyquist 频率 0.5/dt。")
        k = math.tan(math.pi * self.cutoff_hz * self.dt)
        if not math.isfinite(k):
            raise ValueError("截止频率过于接近 Nyquist，无法得到有限滤波系数。")
        self._b = k / (1.0 + k)
        self._a = (1.0 - k) / (1.0 + k)
        if not (math.isfinite(self._b) and math.isfinite(self._a)):
            raise ValueError("无法得到有限滤波系数，请降低截止频率或增大 dt。")
        self._x = 0.0
        self._y = 0.0

    def reset(self, value=0.0):
        """将输入、输出历史同时重置为 ``value``（默认 0）。"""
        value = _finite_real(value, "value")
        self._x = value
        self._y = value

    def update(self, y):
        """输入一个采样值，返回离散低通输出。"""
        y = _finite_real(y, "y")
        result = self._a * self._y + self._b * (y + self._x)
        if not math.isfinite(result):
            raise ValueError("滤波结果超出有限数值范围。")
        self._x, self._y = y, result
        return result

    def attenuation_db(self, frequency):
        """返回离散滤波器在 ``frequency`` Hz 处的幅频衰减（dB）。"""
        frequency = _finite_real(frequency, "frequency")
        if frequency < 0.0:
            raise ValueError("frequency 必须是非负有限数值。")
        if frequency > self.nyquist_hz:
            raise ValueError("frequency 不得超过 Nyquist 频率 0.5/dt。")
        if frequency == 0.0:
            return 0.0
        if frequency >= self.nyquist_hz:
            return -math.inf
        theta = 2.0 * math.pi * frequency * self.dt
        z_inverse = complex(math.cos(theta), -math.sin(theta))
        response = self._b * (1.0 + z_inverse) / (1.0 - self._a * z_inverse)
        magnitude = abs(response)
        if magnitude == 0.0:
            return -math.inf
        return 20.0 * math.log10(magnitude)
