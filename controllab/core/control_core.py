from __future__ import annotations

import csv
import io
import math
import random
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path


MODELS = {"first": "一阶惯性", "second": "二阶振荡", "position": "积分惯性", "double": "双积分"}
SIGNALS = {"step": "阶跃", "square": "方波", "sine": "正弦"}
CONTROLLERS = {"pid": "PID / 串级", "lqr": "LQR 状态反馈", "mpc": "MPC 预测控制"}
# 仅用于 LQR / MPC 的速度估计；"off" 表示沿用仿真的理想速度。
OBSERVERS = {"off": "理想速度", "luenberger": "Luenberger", "kalman": "Kalman"}


@dataclass
class Config:
    controller: str = "pid"
    model: str = "first"
    signal: str = "step"
    gain: float = 1.0
    tau: float = 0.25
    wn: float = 5.0
    zeta: float = 0.35
    kp: float = 1.6
    ki: float = 5.0
    kd: float = 0.0
    tf: float = 0.02
    dt: float = 0.01
    duration: float = 6.0
    target: float = 1.0
    frequency: float = 0.5
    limit: float = 3.0
    delay: float = 0.0
    noise: float = 0.0
    disturbance: float = 0.0
    disturb_at: float = 3.0
    antiwindup: bool = True
    cascade: bool = False
    inner_kp: float = 2.0
    inner_ki: float = 8.0
    rate_limit: float = 3.0
    qy: float = 10.0
    qv: float = 1.0
    effort: float = 0.3
    horizon: int = 20
    smoothness: float = 0.1
    # 2-DOF 设定值加权与积分分离；追加在末尾，避免改变旧参数文件与位置参数的含义。
    b: float = 1.0
    c: float = 0.0
    integral_separation: float = 0.0
    # 速度估计（仅 LQR / MPC）：默认关闭，旧参数文件无需新增字段即可保持原行为。
    observer: str = "off"
    observer_pole_factor: float = 3.0
    observer_q: float = 1e-4
    observer_r: float = 1e-2
    # 完整测量通道，与 PID 微分滤波 tf 分开。0 为严格旁路/关闭。
    measurement_tf: float = 0.0
    measurement_quantum: float = 0.0

    def validate(self):
        if not isinstance(self.model, str) or not isinstance(self.signal, str) or self.model not in MODELS or self.signal not in SIGNALS:
            raise ValueError("模型或输入信号无效。")
        if not isinstance(self.controller, str) or self.controller not in CONTROLLERS:
            raise ValueError("请选择 PID、LQR 或 MPC 控制器。")
        if not isinstance(self.observer, str) or self.observer not in OBSERVERS:
            raise ValueError("速度估计请选择 off、luenberger 或 kalman。")
        for f in fields(self):
            value = getattr(self, f.name)
            if f.name not in ("controller", "model", "signal", "observer", "antiwindup", "cascade"):
                if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                    raise ValueError(f"{f.name} 必须是有限数值。")
        if type(self.antiwindup) is not bool or type(self.cascade) is not bool:
            raise ValueError("开关参数必须是布尔值。")
        bounds = {"gain": (0.001, 100), "tau": (0.0001, 100), "wn": (0.01, 100),
                  "zeta": (0, 5), "dt": (0.0001, 0.2), "duration": (0.1, 120),
                  "tf": (0, 10), "frequency": (0.01, 100), "limit": (0.001, 10000),
                  "noise": (0, 100), "delay": (0, 10), "rate_limit": (0.001, 10000),
                  "disturb_at": (0, 120), "qy": (0.001, 10000), "qv": (0, 10000),
                  "effort": (0.0001, 10000), "smoothness": (0, 10000),
                  "b": (0, 1), "c": (0, 1), "integral_separation": (0, 1e6),
                  "measurement_tf": (0, 10), "measurement_quantum": (0, 10000)}
        for name, (lo, hi) in bounds.items():
            if not lo <= getattr(self, name) <= hi:
                raise ValueError(f"{name} 应在 {lo:g}～{hi:g} 之间。")
        if not 1.5 <= self.observer_pole_factor <= 8.0:
            raise ValueError("observer_pole_factor 应在 1.5～8 之间。")
        if not 0.0 < self.observer_q <= 1.0:
            raise ValueError("observer_q 应大于 0 且不超过 1。")
        if not 0.0 < self.observer_r <= 1e6:
            raise ValueError("observer_r 应大于 0 且不超过 1e6。")
        if any(not 0 <= getattr(self, k) <= 10000 for k in ("kp", "ki", "kd", "inner_kp", "inner_ki")):
            raise ValueError("控制增益应在 0～10000 之间。")
        if abs(self.target) > 10000 or abs(self.disturbance) > 10000:
            raise ValueError("目标值和扰动的绝对值不得超过 10000。")
        if self.duration / self.dt > 60000 or self.duration / self.dt < 10:
            raise ValueError("请设置 10～60000 个采样点（时长 ÷ 采样周期）。")
        if self.signal != "step" and self.frequency * self.dt >= 0.5:
            raise ValueError("输入频率必须低于采样频率的一半。")
        if self.cascade and self.model != "position":
            raise ValueError("串级模式对应积分惯性模型：外环控制位置，内环控制速度。")
        if self.controller != "pid" and self.cascade:
            raise ValueError("LQR / MPC 使用状态反馈，请关闭 PID 串级开关。")
        if self.horizon != int(self.horizon) or not 2 <= self.horizon <= 60:
            raise ValueError("预测步数 N 应为 2～60 之间的整数。")
        if self.controller == "mpc" and self.duration / self.dt > 3000:
            raise ValueError("预测控制每步都要优化，请将采样点数控制在 3000 以内，或增大 Ts。")
        return self

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            raise ValueError("参数文件应包含一个 JSON 对象。")
        unknown = set(data) - {f.name for f in fields(cls)}
        if unknown:
            raise ValueError("参数文件含未知字段：" + ", ".join(sorted(unknown)))
        return cls(**data).validate()


PRESETS = {
    "01  惯性对象 · PI 跟踪": Config(),
    "02  振荡对象 · PID 阻尼": Config(model="second", kp=1.8, ki=2.5, kd=0.55, duration=8),
    "03  位置与速度 · 串级 PI": Config(model="position", cascade=True, kp=3, ki=0, kd=0,
                                         inner_kp=2, inner_ki=8, duration=8),
    "04  双积分 · PD 稳定": Config(model="double", kp=4, ki=0, kd=3, limit=5, duration=8),
    "05  饱和与积分累积": Config(kp=1, ki=8, limit=1.2, target=2, duration=10,
                                   signal="square", frequency=0.1, antiwindup=False),
    "06  时延与抗扰": Config(kp=1.2, ki=3, delay=0.08, disturbance=-0.4, duration=8),
    "07  LQR · 位置与用力的取舍": Config(controller="lqr", model="position", qy=15, qv=1, effort=0.4, dt=0.02, duration=6),
    "08  MPC · 有限输出下的跟踪": Config(controller="mpc", model="first", qy=10, qv=0, effort=0.3, limit=1.4,
                                            horizon=20, smoothness=0.1, dt=0.02, duration=5),
}


class PID:
    def __init__(self, kp, ki, kd, dt, tf, limit, antiwindup=True,
                 b=1.0, c=0.0, integral_separation=0.0):
        self.kp, self.ki, self.kd = kp, ki, kd
        self.dt, self.tf, self.limit = dt, tf, limit
        self.antiwindup = antiwindup
        self.b, self.c = b, c
        self.integral_separation = integral_separation
        self.integral = self.derivative = self.previous = 0.0
        self.ready = False

    def step(self, reference, measured, *, record=None):
        error = reference - measured
        p_term = self.b * reference - measured
        # c=0 时沿用对测量值微分（PI-D），避免设定值阶跃造成微分冲击；
        # c>0 时微分作用于 c*r-y，允许用户显式选择微分冲击。后向欧拉加一阶滤波。
        if self.c == 0.0:
            derivative_source = measured
            raw = -(measured - self.previous) / self.dt if self.ready else 0.0
        else:
            derivative_source = self.c * reference - measured
            # c>0 时显式允许首采样的设定值微分冲击；c=0 仍沿用首采样 D=0。
            prior = self.previous if self.ready else 0.0
            raw = (derivative_source - prior) / self.dt
        alpha = self.tf / (self.tf + self.dt)
        self.derivative = alpha * self.derivative + (1 - alpha) * raw
        self.previous, self.ready = derivative_source, True
        delta_i = self.ki * self.dt * error
        candidate = self.integral + delta_i
        proposed = self.kp * p_term + candidate + self.kd * self.derivative
        # 误差超过阈值时冻结积分（保留已有积分，不清零）；与条件积分抗饱和同时生效。
        separation = self.integral_separation > 0.0 and abs(error) > self.integral_separation
        # 只在积分继续推向饱和方向时冻结，反向误差仍可释放积分。
        blocked = (proposed > self.limit and delta_i > 0) or (proposed < -self.limit and delta_i < 0)
        if not separation and not (self.antiwindup and blocked):
            self.integral = candidate
        proportional = self.kp * p_term
        differential = self.kd * self.derivative
        raw_output = proportional + self.integral + differential
        output = max(-self.limit, min(self.limit, raw_output))
        if record is not None:
            record(reference, measured, error, proportional, self.integral, differential,
                   raw_output, output, separation, self.antiwindup and blocked)
        return output


def pid_loops(c):
    """Build the same outer and inner controllers for simulation and diagnostic replay."""
    pid = PID(c.kp, c.ki, c.kd, c.dt, c.tf, c.rate_limit if c.cascade else c.limit, c.antiwindup,
              c.b, c.c, c.integral_separation)
    # 内环保持原有 PI 结构：1-DOF、始终积分，不使用外环的设定值权重与积分分离。
    inner = PID(c.inner_kp, c.inner_ki, 0, c.dt, c.tf, c.limit, c.antiwindup, 1.0, 0.0, 0.0)
    return pid, inner


def advance(model, y, v, u, dt, gain, tau, wn, zeta):
    """连续对象在零阶保持输入下的解析推进，控制器仅在采样点更新。"""
    if model == "first":
        a = math.exp(-dt / tau)
        return gain * u + (y - gain * u) * a, 0.0
    if model == "position":
        a = math.exp(-dt / tau)
        return y + gain * u * dt + (v - gain * u) * tau * (1 - a), gain * u + (v - gain * u) * a
    if model == "double":
        return y + v * dt + 0.5 * gain * u * dt * dt, v + gain * u * dt
    alpha = zeta * wn
    beta2 = wn * wn - alpha * alpha
    if abs(beta2) < 1e-12:
        c, s = 1.0, dt
    elif beta2 > 0:
        beta = math.sqrt(beta2)
        c, s = math.cos(beta * dt), math.sin(beta * dt) / beta
    else:
        beta = math.sqrt(-beta2)
        c, s = math.cosh(beta * dt), math.sinh(beta * dt) / beta
    a, z = math.exp(-alpha * dt), y - gain * u
    return gain * u + a * (z * c + (v + alpha * z) * s), a * (v * c - (alpha * v + wn * wn * z) * s)


@dataclass
class Trace:
    t: list
    r: list
    y: list
    u: list
    measured: list
    rate: list
    label: str = "当前响应"
    controller_info: str = ""
    raw_measured: list = field(default_factory=list)


class MeasurementChain:
    """Sampled sensor path: noisy sample -> quantization -> causal lowpass.

    The filter starts at zero, just like the plant. Disabled stages are exact
    pass-throughs. Neither stage filters the simulator's ideal velocity.
    """
    def __init__(self, config):
        from controllab.core.impairments import Quantizer, SensorFilter
        self.quantizer = Quantizer(config.measurement_quantum) if config.measurement_quantum else None
        self.filter = SensorFilter(config.measurement_tf, config.dt) if config.measurement_tf else None

    def update(self, value):
        if self.quantizer is not None:
            value, _ = self.quantizer.apply(value)
        if self.filter is not None:
            value = self.filter.update(value)
        return value


class SimulationCancelled(Exception):
    """Cooperative cancellation requested by the desktop simulation worker."""


def simulate(config: Config, cancel_event=None):
    """Run one sampled closed-loop simulation.

    Observer timing (only LQR / MPC with ``config.observer != "off"``): the
    controller at sample ``k`` receives the velocity estimate returned by the
    *previous* ``StateObserver.update`` call.  After ``u[k]`` is computed, the
    observer consumes ``(u[k], measured[k])`` to predict the next sample.  This
    is deliberately "previous estimate for the current control step", never a
    future or not-yet-measured state; the price is one sample of estimate delay.
    The very first sample uses ``v_hat = 0``.  With the default ``"off"`` the
    ideal simulated velocity is passed exactly as before, so every numerical
    trace field is unchanged.  A first-order plant has no velocity state: its
    observer returns ``v_hat = 0.0`` and no velocity is fabricated.  PID and
    cascade modes ignore ``observer`` and say so in ``trace.controller_info``.
    """
    c = config.validate()
    pid, inner = pid_loops(c)
    advanced = None
    if c.controller != "pid":
        from controllab.core.advanced_control import make_controller
        advanced = make_controller(c)
    observer = None
    observer_hint = ""
    if c.observer != "off":
        if advanced is None:
            observer_hint = "速度估计仅用于 LQR / MPC；当前 PID / 串级已忽略该设置。"
        else:
            from controllab.core.observer import StateObserver
            try:
                observer = StateObserver(c, kind=c.observer, pole_factor=c.observer_pole_factor,
                                         process_var=c.observer_q, measurement_var=c.observer_r)
            except ValueError as exc:
                raise ValueError(f"速度观测器配置失败：{exc}") from exc
            # 对象 / 控制器都从零初态开始；观测器用同一初态，避免人为初始误差。
            observer.reset(y0=0.0, v0=0.0)
            if observer.n == 1:
                observer_hint = ("一阶模型没有速度状态：观测器只校正输出，速度保持 0.0，"
                                 "控制仍由测量输出决定，不会伪造速度。")
            else:
                observer_hint = (f"速度估计：{OBSERVERS[c.observer]}（极点倍数 {c.observer_pole_factor:g}，"
                                 f"Q={c.observer_q:g}，R={c.observer_r:g}）；观测器只使用 y/u，"
                                 "控制器使用上一拍估计，本拍测量在算完 u 后才送入观测器。")
    trace = Trace([], [], [], [], [], [], raw_measured=[])
    if advanced is not None:
        trace.controller_info = advanced.describe()
    if observer_hint:
        trace.controller_info = (trace.controller_info + "\n" if trace.controller_info else "") + observer_hint
    measurement = MeasurementChain(c)
    if c.measurement_tf or c.measurement_quantum:
        trace.controller_info += ("\n" if trace.controller_info else "") + (
            f"完整测量链：量化步长 {c.measurement_quantum:g}，低通时间常数 {c.measurement_tf:g} s；"
            "量化后采用后向欧拉低通，初值为0。理想速度通道保持原设置。")
    rng, y, v, history = random.Random(42), 0.0, 0.0, []
    v_hat = 0.0
    count = math.floor(c.duration / c.dt + 1e-9)
    for k in range(count + 1):
        if cancel_event is not None and cancel_event.is_set():
            raise SimulationCancelled()
        t = k * c.dt
        if c.signal == "step":
            r = c.target
        elif c.signal == "square":
            r = c.target if (t * c.frequency) % 1 < 0.5 else -c.target
        else:
            r = c.target * math.sin(2 * math.pi * c.frequency * t)
        raw_measured = y + rng.gauss(0, c.noise) if c.noise else y
        measured = measurement.update(raw_measured)
        if advanced is not None:
            # 关闭观测器时使用理想速度 v；启用时使用上一拍 update 得到的估计。
            u = advanced.step(r, measured, v_hat if observer is not None else v)
        else:
            u = pid.step(r, measured)
        if c.cascade and advanced is None:
            u = inner.step(u, v)
        if observer is not None:
            try:
                _, v_hat = observer.update(u, measured)
            except ValueError as exc:
                raise ValueError(f"速度观测器在 {t:g} s 更新失败：{exc}") from exc
        for seq, val in zip((trace.t, trace.r, trace.y, trace.u, trace.measured, trace.rate), (t, r, y, u, measured, v)):
            seq.append(val)
        trace.raw_measured.append(raw_measured)
        history.append(u)
        if k == count:
            break
        # 任意时延按切换时刻精确分段，避免把非整数采样时延向下取整。
        start = t - c.delay
        idx = math.floor(start / c.dt + 1e-9)
        boundary = (idx + 1) * c.dt + c.delay
        first_dt = min(c.dt, max(0.0, boundary - t))
        disturbance = c.disturbance if t >= c.disturb_at - 1e-10 else 0.0
        for source_idx, span in ((idx, first_dt), (idx + 1, c.dt - first_dt)):
            if span > 1e-12:
                applied = (history[source_idx] if source_idx >= 0 else 0.0) + disturbance
                y, v = advance(c.model, y, v, applied, span, c.gain, c.tau, c.wn, c.zeta)
        if not math.isfinite(y) or not math.isfinite(v) or max(abs(y), abs(v)) > 1e8:
            raise ValueError(f"响应在 {t:g} s 超出计算范围，请降低增益或调整采样周期。")
    return trace


def metrics(trace: Trace, limit=None):
    t, r, y = trace.t, trace.r, trace.y
    n = len(t)
    errors = [a - b for a, b in zip(r, y)]
    iae = sum((abs(errors[i]) + abs(errors[i - 1])) * (t[i] - t[i - 1]) / 2 for i in range(1, n))
    result = {"rmse": math.sqrt(sum(e * e for e in errors) / n), "iae": iae,
              "peak_u": max(map(abs, trace.u)) if trace.u else None,
              "overshoot": None, "rise": None, "settling": None, "tail_error": None,
              "saturation": sum(abs(u) >= limit * (1 - 1e-8) for u in trace.u) / n * 100 if limit else None}
    # 仅为单次非零阶跃计算经典指标；变化输入不套用阶跃定义。
    reference_scale = max(1, max(map(abs, r)))
    changes = [i for i in range(1, n) if abs(r[i] - r[i - 1]) > 1e-7 * reference_scale]
    if len(changes) > 1:
        return result
    onset = changes[0] if changes else 0
    initial, target = y[max(0, onset - 1)], r[-1]
    amplitude = target - initial
    if abs(amplitude) < 1e-9 or n - onset < 5:
        return result
    normalized = [(v - initial) / amplitude for v in y[onset:]]
    result["overshoot"] = max(0, max(normalized) - 1) * 100
    crossings = []
    for level in (0.1, 0.9):
        found = None
        for j, val in enumerate(normalized):
            if val >= level:
                idx = onset + j
                if j == 0:
                    found = t[idx]
                else:
                    prev = normalized[j - 1]
                    found = t[idx - 1] + (t[idx] - t[idx - 1]) * (level - prev) / (val - prev)
                break
        crossings.append(found)
    if all(v is not None for v in crossings):
        result["rise"] = crossings[1] - crossings[0]
    outside = [j for j, val in enumerate(normalized) if abs(val - 1) > 0.02]
    after = outside[-1] + 1 if outside else 0
    if after < len(normalized):
        result["settling"] = t[onset + after] - t[onset]
    tail = y[max(onset, n - max(1, (n - onset) // 10)):]
    result["tail_error"] = target - sum(tail) / len(tail)
    return result


def csv_text(trace):
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    writer.writerow(["time_s", "reference", "output", "control", "measured", "rate"])
    for row in zip(trace.t, trace.r, trace.y, trace.u, trace.measured, trace.rate):
        writer.writerow([f"{x:.10g}" for x in row])
    return stream.getvalue()


def read_csv(path):
    raw = Path(path).read_bytes()
    if len(raw) > 30_000_000:
        raise ValueError("请选择小于 30 MB 的 CSV 文件。")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("gb18030")
    try:
        dialect = csv.Sniffer().sniff(text[:8000], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    reader = csv.DictReader(io.StringIO(text), dialect=dialect)
    headers = reader.fieldnames
    if not headers or len(set(headers)) != len(headers):
        raise ValueError("CSV 需要一行不重复的列名。")
    rows = []
    for row in reader:
        if len(rows) >= 150000:
            raise ValueError("CSV 超过 150000 行，请先截取需要分析的实验区间。")
        rows.append(row)
    if len(rows) < 5:
        raise ValueError("CSV 至少需要 5 行有效数据。")
    return headers, rows


def trace_from_rows(rows, time_col, ref_col, out_col, control_col=None, milliseconds=False):
    if len(rows) < 5:
        raise ValueError("CSV 至少需要 5 行有效数据。")
    trace = Trace([], [], [], [], [], [], "实测记录")
    for i, row in enumerate(rows, 2):
        try:
            values = [float(row[c]) for c in (time_col, ref_col, out_col)]
            values.append(float(row[control_col]) if control_col else 0.0)
        except (ValueError, TypeError, KeyError):
            raise ValueError(f"CSV 第 {i} 行有空值或非数值，请检查所选列。") from None
        if not all(math.isfinite(x) for x in values):
            raise ValueError(f"CSV 第 {i} 行包含 NaN 或无穷大。")
        t, r, y, u = values
        if milliseconds:
            t /= 1000
        if trace.t and t <= trace.t[-1]:
            raise ValueError(f"CSV 第 {i} 行的时间没有严格递增。")
        for seq, val in zip((trace.t, trace.r, trace.y, trace.u, trace.measured, trace.rate), (t, r, y, u, y, 0)):
            seq.append(val)
    origin = trace.t[0]
    trace.t = [t - origin for t in trace.t]
    return trace


def step_onset(u):
    """Locate a single input step with enough samples on both sides."""
    if len(u) < 23:
        raise ValueError("阶跃前至少需 3 个采样点，阶跃后至少需 20 个采样点。")
    scale = max(max(u) - min(u), 1e-12)
    changes = (i for i in range(1, len(u)) if abs(u[i] - u[i - 1]) > scale * 0.01)
    onset = next(changes, None)
    if onset is None or next(changes, None) is not None:
        raise ValueError("辨识需要控制量列中恰好一个开环输入阶跃，并包含阶跃前数据。")
    if onset < 3 or len(u) - onset < 20:
        raise ValueError("阶跃前至少需 3 个采样点，阶跃后至少需 20 个采样点。")
    return onset


def open_loop_step_levels(u, y):
    """Read the input edge and the measured pre-step and settled plateaus."""
    onset = step_onset(u)
    delta_u = float(u[-1]) - float(u[0])
    if abs(delta_u) < 1e-9:
        raise ValueError("输入阶跃幅值过小。")
    initial = float(sum(y[:onset]) / onset)
    tail = y[-max(5, (len(u) - onset) // 10):]
    final = float(sum(tail) / len(tail))
    delta_y = final - initial
    if abs(delta_y) < 1e-9:
        raise ValueError("输出变化过小，无法辨识。")
    if (max(tail) - min(tail)) > 0.05 * abs(delta_y):
        raise ValueError("末段波动超过响应幅值的 5%，请等待稳定或截取正确区间。")
    return onset, delta_u, initial, delta_y


def step_crossing(t, y, onset, initial, delta_y, level):
    """Read a fractional response crossing relative to the input edge."""
    for j in range(onset + 1, len(y)):
        a = (y[j-1] - initial) / delta_y
        b = (y[j] - initial) / delta_y
        if a <= level <= b and b > a:
            return float(t[j-1] + (t[j] - t[j-1])*(level-a)/(b-a) - t[onset])
    raise ValueError("没有找到有效响应交点，请确认是单调、已稳定的一阶开环响应。")


def identify_first_order(trace):
    """由开环输入阶跃的 28.3%/63.2% 交点估计 FOPDT；不接受多阶跃数据。"""
    onset, delta_u, initial, delta_y = open_loop_step_levels(trace.u, trace.y)
    times = [step_crossing(trace.t, trace.y, onset, initial, delta_y, level)
             for level in (1 - math.exp(-1 / 3), 1 - math.exp(-1))]
    tau = 1.5 * (times[1] - times[0])
    delay = times[1] - tau
    if tau <= 0 or delay < -2 * (trace.t[1] - trace.t[0]):
        raise ValueError("数据不满足正时间常数的一阶时延模型。")
    return {"gain": delta_y / delta_u, "tau": tau, "delay": max(0, delay)}


def export_c(config):
    c = config.validate()
    if c.controller != "pid":
        raise ValueError("C 导出目前对应 PID / 串级模块；LQR 和 MPC 可保存完整参数并导出仿真数据。")
    def cf(value):
        s = f"{value:.9g}"
        return s + ("f" if "." in s or "e" in s else ".0f")
    header = '''#ifndef CONTROL_PID_H
#define CONTROL_PID_H
/* 通用算法模块：不配置外设；请在固定采样周期内调用。 */
typedef struct { float integral, derivative, previous; int ready; } PidState;
typedef struct { PidState outer, inner; } ControlState;
void Control_Reset(ControlState *state);
/* measured_rate 仅在串级模式使用，单位必须为 output/s。
 * 外环使用生成的 b/c/积分分离参数；内环保持 1-DOF PI。
 * 调用前先 Control_Reset；非有限输入、内部状态或运算溢出会清零两环并返回 0。 */
float Control_Update(ControlState *state, float reference, float measured, float measured_rate);
#endif
'''
    source = '''#include "control_pid.h"
#include <math.h>

/* 后向欧拉积分；P=Kp*(b*r-y)，D 作用于 c*r-y（c=0 即对测量值微分）并一阶滤波；
 * |e|>sep 时冻结积分（不清零），sep=0 表示始终积分；条件积分抗饱和同时生效。 */
static int pid_state_finite(const PidState *s)
{
    return isfinite(s->integral) && isfinite(s->derivative) && isfinite(s->previous);
}

static int pid_step(PidState *s, float r, float y, float kp, float ki,
                      float kd, float dt, float tf, float limit, int aw,
                      float b, float c, float sep, float *result)
{
    float e, p, src, raw, a, derivative;
    float delta, candidate, proposed, integral, out;
    int frozen;
    if (!pid_state_finite(s)) return 0;
    e = r - y;
    p = b * r - y;
    src = y - c * r;
    if (!isfinite(e) || !isfinite(p) || !isfinite(src)) return 0;
    raw = s->ready ? -(src - s->previous) / dt : (c == 0.0f ? 0.0f : -src / dt);
    a = tf / (tf + dt);
    if (!isfinite(raw) || !isfinite(a)) return 0;
    derivative = a * s->derivative + (1.0f - a) * raw;
    if (!isfinite(derivative)) return 0;
    delta = ki * dt * e;
    candidate = s->integral + delta;
    if (!isfinite(delta) || !isfinite(candidate)) return 0;
    proposed = kp * p + candidate + kd * derivative;
    if (!isfinite(proposed)) return 0;
    frozen = sep > 0.0f && (e > sep || e < -sep);
    integral = s->integral;
    if (!frozen && !(aw && ((proposed > limit && delta > 0.0f) ||
                            (proposed < -limit && delta < 0.0f))))
        integral = candidate;
    out = kp * p + integral + kd * derivative;
    if (!isfinite(out)) return 0;
    /* Commit only a completely finite step. The caller resets BOTH loops on failure. */
    s->integral = integral;
    s->derivative = derivative;
    s->previous = src;
    s->ready = 1;
    *result = out > limit ? limit : (out < -limit ? -limit : out);
    return 1;
}

void Control_Reset(ControlState *state)
{
    ControlState zero = {{0.0f, 0.0f, 0.0f, 0}, {0.0f, 0.0f, 0.0f, 0}};
    if (state) *state = zero;
}

float Control_Update(ControlState *state, float reference, float measured, float measured_rate)
{
    float u;
    if (!state) return 0.0f;
    if (!isfinite(reference) || !isfinite(measured) || !isfinite(measured_rate)
            || !pid_state_finite(&state->outer) || !pid_state_finite(&state->inner)) {
        Control_Reset(state);
        return 0.0f;
    }
'''
    source += f"    /* 固定周期 Ts = {c.dt:g} s；增益采用连续时间定义。 */\n"
    source += f"    /* 外环：b={c.b:g}, c={c.c:g}, 积分分离阈值={c.integral_separation:g}。 */\n"
    if c.measurement_tf or c.measurement_quantum:
        header = header.replace("PidState outer, inner;", "PidState outer, inner; float measurement;")
        header = header.replace("* 外环使用生成的 b/c/积分分离参数；内环保持 1-DOF PI。",
                                "* measured 是未滤波测量；模块先量化再低通，勿在外部重复执行。\n * 外环使用生成的 b/c/积分分离参数；内环保持 1-DOF PI。")
        source = source.replace("{0.0f, 0.0f, 0.0f, 0}};", "{0.0f, 0.0f, 0.0f, 0}, 0.0f};")
        source += "    /* 完整测量链，与微分通道 tf 无关；只处理 measured。 */\n"
        source += ("    if (!isfinite(state->measurement)) { Control_Reset(state); return 0.0f; }\n")
        if c.measurement_quantum:
            source += (f"    float scaled = measured / {cf(c.measurement_quantum)};\n"
                       "    if (!isfinite(scaled)) { Control_Reset(state); return 0.0f; }\n"
                       f"    measured = {cf(c.measurement_quantum)} * copysignf(floorf(fabsf(scaled) + 0.5f), scaled);\n")
        if c.measurement_tf:
            alpha = c.measurement_tf/(c.measurement_tf+c.dt)
            source += (f"    measured = {cf(alpha)} * state->measurement + {cf(1-alpha)} * measured;\n")
        source += ("    if (!isfinite(measured)) { Control_Reset(state); return 0.0f; }\n"
                   "    state->measurement = measured;\n")
    args = ", ".join(cf(x) for x in (c.kp, c.ki, c.kd, c.dt, c.tf, c.rate_limit if c.cascade else c.limit))
    source += (f"    if (!pid_step(&state->outer, reference, measured, {args}, {int(c.antiwindup)}, "
               f"{cf(c.b)}, {cf(c.c)}, {cf(c.integral_separation)}, &u)) {{\n"
               "        Control_Reset(state);\n        return 0.0f;\n    }\n")
    if c.cascade:
        args = ", ".join(cf(x) for x in (c.inner_kp, c.inner_ki, 0, c.dt, c.tf, c.limit))
        source += (f"    /* 内环保持 1-DOF PI，不受外环 b/c/积分分离影响。 */\n"
                   f"    if (!pid_step(&state->inner, u, measured_rate, {args}, {int(c.antiwindup)}, "
                   f"1.0f, 0.0f, 0.0f, &u)) {{\n"
                   "        Control_Reset(state);\n        return 0.0f;\n    }\n")
    source += "    return u;\n}\n"
    return header, source
