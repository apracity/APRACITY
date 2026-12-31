"""Shared model, controller and sampling constraints without solver imports."""
from __future__ import annotations

import math
from dataclasses import dataclass, fields

BOUNDS = {"gain": (0.001, 100), "tau": (0.0001, 100), "wn": (0.01, 100),
          "zeta": (0, 5), "dt": (0.0001, 0.2), "duration": (0.1, 120),
          "tf": (0, 10), "frequency": (0.01, 100), "limit": (0.001, 10000),
          "noise": (0, 100), "delay": (0, 10), "rate_limit": (0.001, 10000),
          "disturb_at": (0, 120), "qy": (0.001, 10000), "qv": (0, 10000),
          "effort": (0.0001, 10000), "smoothness": (0, 10000),
          "b": (0, 1), "c": (0, 1), "integral_separation": (0, 1e6),
          "measurement_tf": (0, 10), "measurement_quantum": (0, 10000)}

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
        for name, (lo, hi) in BOUNDS.items():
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
