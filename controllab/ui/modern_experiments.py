"""Definitions and readouts for the local teaching experiments, independent of window layout."""
from dataclasses import dataclass
from collections.abc import Callable
from controllab.core.modern_lab import compare_observers, feedback, modal_structure, pendulum, spring, trajectory_tracking
from controllab.ui.design_theme import PALETTE
from controllab.ui.parameter_slider import SliderRange

BLUE, ORANGE, GREEN, MUTED = (PALETTE[k] for k in ("blue","orange","green","muted"))

@dataclass(frozen=True)
class Experiment:
    calculate: Callable
    lesson: str
    hint: str
    advanced: list
    fields: tuple

@dataclass(frozen=True)
class Number:
    default: float
    limits: SliderRange


def number(default, minimum, maximum, step=None, *, bend=None):
    return Number(default, SliderRange(minimum, maximum, step, bend))


EXPERIMENTS = {
    "状态方程": Experiment(spring, "从力到位移", "改变质量或刚度，比较小车的振荡周期和平衡位置。", ["c","signal","v0"], (
        ("m", "质量 m / kg", number(1, .5, 3, .05)),
        ("c", "阻尼 c / (N·s/m)", number(1, 0, 5, .05)),
        ("k", "刚度 k / (N/m)", number(4, .5, 12, .1)),
        ("p0", "初位移 / m", number(0, -.5, .5, .01)),
        ("v0", "初速度 / (m/s)", number(0, -2, 2, .05)),
        ("signal", "施力方式", (("恒力阶跃", "step"), ("正弦 0.5 Hz", "sine"))),
        ("force", "输入幅值 / N", number(1, -4, 4, .1)),
    )),
    "可控性与可观性": Experiment(modal_structure, "可控性与可观性", "分别把 B₂ 或 C₂ 拉到 0，核对内部响应、传感器输出与矩阵秩。", ["decay", "force"], (
        ("input_coupling", "执行器耦合 B₂", number(1, 0, 1, .01)),
        ("output_coupling", "传感器耦合 C₂", number(1, 0, 1, .01)),
        ("initial", "模态 2 初态", number(.6, -1, 1, .01)),
        ("decay", "衰减率 / s⁻¹", number(2.5, 1.5, 5, .05)),
        ("force", "输入幅值", number(1, -2, 2, .05)),
    )),
    "反馈与观测器": Experiment(feedback, "用位置估计速度", "位置噪声使用固定种子。打开更多参数可改变初始估计偏差、观测极点、实际刚度和 LQR 权重。", ["p0","offset","factor","stiffness","qy","qv","effort"], (
        ("method", "控制设计", (("极点 −2、−3", "pole"), ("极点 −4、−6", "fast"), ("离散 LQR", "lqr"))),
        ("ideal", "反馈用什么", (("估计状态", False), ("理想状态", True))),
        ("r", "位置目标 / m", number(.2, -.6, .6, .01)),
        ("p0", "小车初位移 / m", number(0, -.6, .6, .01)),
        ("offset", "初始估计偏差¹", (("有", True), ("无", False))),
        ("noise", "位置噪声 σ / m", number(0, 0, .06, .001)),
        ("factor", "观测极点倍数 f", number(4, 1, 12, .25)),
        ("limit", "施力上限 ±N", number(4, .2, 12, .1)),
        ("stiffness", "实际刚度 / (N/m)", number(4, .5, 12, .1)),
        ("qy", "LQR 位置权重", number(25, .1, 250, bend=2)),
        ("qv", "LQR 速度权重", number(1, 0, 20, .1)),
        ("effort", "LQR 用力权重 R", number(1, .01, 20, bend=.05)),
    )),
    "Kalman 估计": Experiment(compare_observers, "龙伯格与 Kalman 对照", "改变实际噪声或估计器的 Q/R，比较同一记录上的估计与误差。", ["factor"], (
        ("measurement_sigma", "测量噪声 σ / m", number(.02, 0, .15, .001)),
        ("process_sigma", "每步状态噪声 σ", number(.003, 0, .03, .0005)),
        ("process_var", "Kalman 设定 Q", number(9e-6, 1e-9, .01, bend=1e-9)),
        ("measurement_var", "Kalman 设定 R", number(4e-4, 1e-7, .1, bend=1e-7)),
        ("factor", "龙伯格极点倍数", number(4, 1, 12, .25)),
    )),
    "单摆与线性化": Experiment(pendulum, "单摆与局部线性化", "保持两模型初态相同，比较过零时刻与角差。", [], (
        ("angle", "初始角 / °", number(15, -170, 170, 1)),
        ("omega", "初角速度 / (rad/s)", number(0, -3, 3, .05)),
        ("damping", "阻尼 / (N·m·s/rad)", number(.12, 0, 1, .01)),
    )),
    "滑台轨迹与前馈": Experiment(trajectory_tracking, "给滑台规划一次移动", "固定行程和限值，切换轨迹或前馈，对照误差与施加力。", ["vmax","amax","jmax","mass"], (
        ("profile", "参考轨迹", (("梯形速度", "trapezoid"), ("限跃度 S 形", "s_curve"))),
        ("distance", "行程 / m", number(.6, -1, 1, .01)),
        ("feedforward", "模型前馈", (("开", True), ("关", False))),
        ("limit", "力限幅 ±N", number(4, .2, 12, .1)),
        ("vmax", "限速 / (m/s)", number(.35, .1, .8, .01)),
        ("amax", "限加速度 / (m/s²)", number(.7, .15, 2, .05)),
        ("jmax", "限跃度 / (m/s³)", number(2.8, .3, 10, .1)),
        ("mass", "实际质量 / kg", number(1, .25, 3, .05)),
    )),
}

def _series(name, key, color=BLUE, dash=False, x="time"):
    return name, color, x, key, dash


def _charts(topic):
    if topic == "可控性与可观性":
        return [
            ("模态 1", "time", [_series("x₁", "x1")], "时间 / s"),
            ("模态 2", "time", [_series("x₂", "x2", GREEN)], "时间 / s"),
            ("传感器输出", "time", [_series("y", "y"), _series("C₂x₂", "y2", ORANGE, True)], "时间 / s"),
            ("已知输入 u", "time", [_series("u", "u", GREEN)], "时间 / s"),
        ]
    if topic == "Kalman 估计":
        return [
            ("位置 / m", "time", [_series("真值", "p"), _series("测量", "y", MUTED, True),
                                _series("Kalman", "pk", GREEN)], "时间 / s"),
            ("速度 / (m/s)", "time", [_series("真值", "v"), _series("龙伯格", "vl", ORANGE, True),
                                     _series("Kalman", "vk", GREEN)], "时间 / s"),
            ("速度估计误差 / (m/s)", "time", [_series("龙伯格", "el", ORANGE, True),
                                             _series("Kalman", "ek", GREEN)], "时间 / s"),
            ("已知输入 / N", "time", [_series("u", "u")], "时间 / s"),
        ]
    if topic == "单摆与线性化":
        return [
            ("摆杆运动 · 下垂为零", "pendulum", [], ""),
            ("角度 θ / rad", "time", [_series("非线性", "theta"), _series("线性", "linear", ORANGE, True)], "时间 / s"),
            (
                "相平面 · 纵轴 ω / (rad/s)",
                "phase",
                [_series("非线性", "omega", x="theta"), _series("线性", "rate", ORANGE, True, "linear")],
                "角度 θ / rad",
            ),
            ("同刻角差 / rad", "time", [_series("非线性 − 线性", "error", GREEN)], "时间 / s"),
        ]
    motion = ("小车运动 · 向右为正", "cart", [], "")
    if topic == "滑台轨迹与前馈":
        return [
            motion,
            ("位移 / m", "time", [_series("滑台", "p"), _series("参考", "r", ORANGE, True)], "时间 / s"),
            ("速度 / (m/s)", "time", [_series("滑台", "v"), _series("参考", "vr", ORANGE, True)], "时间 / s"),
            ("参考加速度 / (m/s²)", "time", [_series("规划", "ar", GREEN)], "时间 / s"),
            ("跟踪误差 / m", "time", [_series("参考 − 滑台", "error", GREEN)], "时间 / s"),
            ("控制力 / N", "time", [_series("前馈", "ff", GREEN), _series("请求", "request", ORANGE, True),
                                   _series("施加", "u")], "时间 / s"),
        ]
    if topic == "状态方程":
        return [
            motion,
            ("位移 p / m", "time", [_series("仿真位置", "p")], "时间 / s"),
            ("速度 v / (m/s)", "time", [_series("仿真速度", "v")], "时间 / s"),
            ("施加力 u / N", "time", [_series("保持输入", "u", GREEN)], "时间 / s"),
        ]
    return [
        motion,
        (
            "位移 p / m",
            "time",
            [
                _series("模拟测量", "y", MUTED),
                _series("真值", "p"),
                _series("估计", "ph", ORANGE, True),
                _series("目标", "r", GREEN, True),
            ],
            "时间 / s",
        ),
        ("速度 v / (m/s)", "time", [_series("真值", "v"), _series("估计", "vh", ORANGE, True)], "时间 / s"),
        ("位置误差 / m", "time", [_series("p − p̂", "ep", GREEN)], "时间 / s"),
        ("速度误差 / (m/s)", "time", [_series("v − v̂", "ev", GREEN)], "时间 / s"),
        ("控制力 / N", "time", [_series("请求", "request", ORANGE, True), _series("施加", "u")], "时间 / s"),
    ]

def sample_readout(run, i):
    data = run.data
    if "x2" in data:
        current = f"x₁ {data['x1'][i]:+.3f}    x₂ {data['x2'][i]:+.3f}    y {data['y'][i]:+.3f}"
    elif "pk" in data:
        current = (f"速度真值 {data['v'][i]:+.3f} m/s    龙伯格 {data['vl'][i]:+.3f} m/s    "
                   f"Kalman {data['vk'][i]:+.3f} m/s")
    elif "theta" in data:
        current = (
            f"非线性 {data['theta'][i]:+.4f} rad，{data['omega'][i]:+.3f} rad/s   ·   "
            f"线性 {data['linear'][i]:+.4f} rad，{data['rate'][i]:+.3f} rad/s   ·   角差 {data['error'][i]:+.4f} rad"
        )
    elif "ar" in data:
        current = (f"位置 {data['p'][i]:+.4f} m   参考 {data['r'][i]:+.4f} m   "
                   f"误差 {data['error'][i]:+.4f} m   施加力 {data['u'][i]:+.3f} N")
    elif "ph" in data:
        current = (
            f"p / p̂ = {data['p'][i]:+.3f} / {data['ph'][i]:+.3f} m   ·   v / v̂ = {data['v'][i]:+.3f} / {data['vh'][i]:+.3f} m/s\n"
            f"测量 {data['y'][i]:+.3f} m   ·   eₚ {data['ep'][i]:+.3f} m，eᵥ {data['ev'][i]:+.3f} m/s   ·   施加 {data['u'][i]:+.3f} N"
        )
    else:
        current = (
            f"位置 {data['p'][i]:+.4f} m   ·   速度 {data['v'][i]:+.4f} m/s   ·   施加力 {data['u'][i]:+.3f} N"
        )
    return current
