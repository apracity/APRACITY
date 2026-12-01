"""Action cards for capture, processing, model choice, control and real review.

This module does not import the application or connect to hardware. Explicit
button presses dispatch a small action key to the application's callback.
"""
from __future__ import annotations

from dataclasses import dataclass
import tkinter as tk
from tkinter import ttk


@dataclass(frozen=True)
class GuideStep:
    title: str
    detail: str
    action: str
    button: str
    state: str
    enabled: bool


@dataclass(frozen=True)
class GuideContent:
    title: str
    steps: tuple[GuideStep, ...]
    reading: str
    stopping: str


ACTION_KEYS = frozenset({
    "import_data", "apply_data", "send_identification", "back_data", "load_id_demo",
    "fit_model", "transfer_model", "open_auto_tuning", "run_control", "pin_baseline",
    "open_devices", "start_demo_capture", "send_capture", "show_protocol", "show_audit",
    "run_guided_example", "open_review", "register_deployed", "compare_recording",
    "show_sampling_health", "show_frequency", "show_diagnosis",
})


def _step(title, detail, action, button, done=False, ready=True, enabled=None):
    return GuideStep(title, detail, action, button, "done" if done else "current" if ready else "blocked",
                     bool(ready if enabled is None else enabled))


def guidance_for(page, state=None):
    """Build instructions from flags; inspecting state never executes an action."""
    state = {} if state is None else dict(state)
    loaded = bool(state.get("data_loaded", False))
    has_input = bool(state.get("has_input", False))
    processed = loaded and bool(state.get("processed_ok", False))
    fitted = bool(state.get("id_fitted", False))
    transferable = fitted and bool(state.get("id_transferable", False))
    trace = bool(state.get("has_trace", False))
    connected = bool(state.get("device_connected", False))
    review_loaded = bool(state.get("review_loaded", False))
    registered = bool(state.get("device_config_registered", False))
    reviewed = bool(state.get("review_compared", False))
    try:
        samples = max(0, int(state.get("samples", state.get("sample_count", 0))))
    except (TypeError, ValueError, OverflowError):
        samples = 0
    if page == "signal":
        algorithm_tip = {
            "raw": "先观察原始波形与频谱，再选择需要处理的成分。",
            "moving_average": "用 − / + 调窗口；窗口大更平滑，也更容易滞后。",
            "median": "尖峰先试中值；窗口步进用 2，观察真实窄脉冲。",
            "lowpass": "用 − / + 调截止频率；调低后同时检查噪声与延迟。",
            "butterworth": "先调截止频率；观察频谱衰减和波形相位滞后。",
            "notch": "先找频谱干扰峰；对准中心频率，再调 Q 控制带宽。",
            "savgol": "先小窗口、低阶数，比较波形细节；这是离线处理。",
            "kalman": "Q 大更跟随，R 大更平滑；步进按实际系数相加减。",
            "detrend": "先试 0 / 1 阶；去趋势会改变绝对水平，别当原始输出。",
        }.get(state.get("signal_algorithm"), "比较原始与处理后；频谱看干扰是否减弱。")
        return GuideContent("数据处理", (
            _step("01 准备数据", "时间列、测量 y；辨识还需实际输入 u。", "import_data", "导入 / 映射数据", loaded),
            _step("02 调系数、看变化", algorithm_tip, "apply_data", "应用当前算法", processed, loaded),
            _step("03 送去辨识", "保留原始 y 和实际 u，避免把目标 r 当输入。" if has_input else "缺少实际输入 u：先重新映射输入列。",
                  "send_identification" if has_input else "import_data", "送入模型辨识" if has_input else "补充输入 u",
                  fitted and has_input, processed and has_input, processed if has_input else True),
        ), "第 2 步：保留第 1 步采集的原始记录。残差是移除成分；更平滑不等于更准确。",
           "停止条件：真实突变被抹平或延迟明显增大，就减小处理强度。")
    if page == "data":
        method = state.get("identification_method", "auto")
        automatic = method == "auto"
        step_method = method in ("step_63", "step_peak", "step")
        minimum = 60 if automatic else 30
        enough = loaded and has_input and samples >= minimum
        excitation = "一个有前后稳态的开环阶跃" if step_method else "多次输入变化"
        replay = ("读响应特征，把同输入的模型曲线与实测叠图。"
                  if step_method else "检查留出段自由回放和模型参数。")
        return GuideContent("模型辨识", (
            _step("01 检查输入与区间", f"至少 {minimum} 点，包含{excitation}；默认用原始 y。" if has_input else "当前缺少实际输入 u；目标 r 不能代替。",
                  "back_data", "回数据处理", enough),
            _step("02 估计参数与回放", replay, "fit_model", "运行模型辨识", fitted, enough),
            _step("03 应用选型与控制器", "检查推荐控制器、初始状态与输入限幅，再应用。" if transferable else "误差接近、激励不足或映射失败时先补数据。",
                  "transfer_model", "应用到第 4 步", bool(state.get("id_transfer_applied", False)), transferable),
        ), "第 3 步：从电机方程确定模型结构。用开环阶跃或实测 Bode 分析动态，再拿另一份记录复验。",
           "回放有偏差时，检查输入输出时间对齐、模型阶次和时延。")
    if page == "sim":
        method = state.get("controller", "pid")
        tip = {"pid": "先调 Kp，再用 Ki 减小稳态误差；少量 Kd 抑制超调。",
               "lqr": "先固定 R 调 Qy，再调 R；每次只改一个权重对照。",
               "mpc": "先调 Qy / R，再调 Δu 平稳指令；N × Ts 是预测时长。"}.get(method, "选择控制方法后，一次改一个参数比较。")
        return GuideContent("控制调试", (
            _step("01 确认对象与目标", "选择对象、采样周期和输出限幅；先试保守参数。", "open_auto_tuning", "打开调参助手",
                  bool(state.get("model_ready", trace or transferable))),
            _step("02 运行、看响应", tip, "run_control", "运行当前仿真", trace),
            _step("03 准备实测复盘", "固定对照后，登记设备实际所用参数并采下一轮。", "open_review", "去第 5 步复盘",
                  review_loaded and registered and reviewed, trace),
        ), "第 4 步：固定时域对照，切换“频域体检与极点”检查当前离散实现；需要归档时点“导出报告”，把时域、频域、体检、诊断与证据边界写成单文件 HTML。本地仿真不等于设备验证。",
           "停止条件：发散、振荡或长时间饱和先减弱控制；到第 5 步用设备数据复盘。")
    if page == "debug":
        return GuideContent("设备与采集", (
            _step("01 核对 COM 与协议", "蓝牙串口也选 COM；波特率、协议须与设备一致。", "open_devices", "查看接入区域", connected),
            _step("02 采集、核对波形", "设备已连接：观察真实波形，不切换模拟。" if connected else "可先用模拟采集验证流程；模拟不代表硬件连接。",
                  "start_demo_capture", "模拟采集", samples >= 5, True, not connected),
            _step("03 送入数据处理", "检查 CRC、丢帧和时间顺序，再保存或分析。", "send_capture", "送入第 2 步",
                  bool(state.get("capture_sent", False)), samples >= 5),
        ), "第 1 步：u 是实际施加量，y 是测量，r 是目标。打开“采样与时序体检”查看间隔、缺帧和高频风险。",
           "停止条件：CRC 错误、掉线或时间跳变先排查链路；连接设备需在 COM 区域明确操作。")
    if page == "review":
        confirmed = bool(state.get("device_config_confirmed", registered))
        ready = review_loaded and registered and confirmed
        return GuideContent("实测复盘", (
            _step("01 选择本轮实测记录", "载入设备调控后的 t / u / 原始 y / r，保留同一时间轴。",
                  "open_review", "选择复盘记录", review_loaded),
            _step("02 登记并核对实机参数", "复制采集时设备实际使用的参数，再勾选已核对；登记不等于下发。",
                  "register_deployed", "登记控制页参数", registered and confirmed, True),
            _step("03 比较偏差，再微调", "比较实测与仿真；先解释模型偏差，再算局部建议、采下一轮。" if ready else
                  "先载入实测记录、登记并核对参数，再比较。",
                  "compare_recording", "比较实测与仿真", reviewed and ready, ready),
        ), "第 5 步：对比后打开“体检与诊断”，根据证据验证可能原因，再按下一轮实验建议采集。",
           "停止条件：模型偏差大或条件不匹配时先重采、重辨识；微调后回第 1 步验证，不自动写入设备。")
    if page == "overview":
        return GuideContent("完整调试流程", (
            _step("01 采集 → 数据处理", "采集或导入 t / u / y / r；保留原始波形再处理。",
                  "open_devices", "从第 1 步采集开始", processed),
            _step("02 辨识选型 → 仿真应用", "比较模型与控制器，看候选依据再采用到控制页。", "run_guided_example", "试辨识与控制示例",
                  trace and transferable and bool(state.get("id_transfer_applied", state.get("model_ready", False)))),
            _step("03 实测复盘 → 下一轮", "登记实机参数，对照新实测记录，微调后重新采集。", "open_review", "进入第 5 步复盘",
                  review_loaded and registered and reviewed),
        ), "闭环顺序：1 采集 → 2 处理 → 3 辨识选型 → 4 仿真应用 → 5 实测复盘 → 回到 1。",
           "第 6 项使用说明只提供当前操作入口；每轮核对原始记录、模型和实机参数，逐项验证改动。")
    raise ValueError("指引页面应为 debug、signal、data、sim、review 或 overview。")


class GuidancePanel(ttk.Frame):
    TOPICS = {"跟随当前页面": None, "完整流程": "overview", "设备与采集": "debug", "数据处理": "signal",
              "模型辨识": "data", "控制调试": "sim", "实测复盘": "review"}

    def __init__(self, parent, colors, font, on_action, compact=True):
        super().__init__(parent, style="Panel.TFrame")
        self.colors, self.font, self.on_action = colors, font, on_action
        self.compact = compact
        self.page, self.context, self.expanded = "signal", {}, False
        self.content = None
        self.topic = tk.StringVar(value="跟随当前页面")
        self.header = ttk.Frame(self, style="Card.TFrame", padding=(8, 2))
        self.header.pack(fill="x")
        self.toggle_button = self._button(self.header, "▸ 使用说明 / 当前任务", self.toggle)
        self.toggle_button.pack(side="left")
        self.heading = ttk.Label(self.header, text="", style="Card.TLabel", foreground=colors["muted"], font=(font, -12))
        self.heading.pack(side="left", padx=10)
        self.example_button = self._button(self.header, "跑一遍示例", lambda: self.dispatch("run_guided_example"), accent=True)
        self.example_button.pack(side="right")
        topic = ttk.Combobox(self.header, textvariable=self.topic, values=list(self.TOPICS), state="readonly", width=13, font=(font, -12))
        topic.pack(side="right", padx=(6, 8))
        topic.bind("<<ComboboxSelected>>", lambda event: self._render())
        self.body = ttk.Frame(self, style="Card.TFrame", padding=(8, 0, 8, 3))
        self.steps_frame = ttk.Frame(self.body, style="Card.TFrame")
        self.steps_frame.pack(fill="x")
        self.step_widgets = []
        for index in range(3):
            self.steps_frame.columnconfigure(index, weight=1, uniform="guide")
            card = tk.Frame(self.steps_frame, bg=colors["field"], highlightthickness=1, highlightbackground=colors["line"])
            card.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 6, 0))
            title_row = tk.Frame(card, bg=colors["field"])
            title_row.pack(fill="x", padx=7, pady=(3, 0))
            title = tk.Label(title_row, bg=colors["field"], fg=colors["ink"], font=(font, -12, "bold"), anchor="w", bd=0, padx=0, pady=0)
            title.pack(side="left")
            badge = tk.Label(title_row, bg=colors["field"], font=(font, -11), anchor="e", bd=0, padx=0, pady=0)
            badge.pack(side="right")
            detail = tk.Label(card, bg=colors["field"], fg=colors["muted"], font=(font, -11), anchor="nw", justify="left", wraplength=250, height=2, bd=0, padx=0, pady=0)
            detail.pack(fill="x", padx=7, pady=(2, 2))
            button = self._button(card, "", lambda row=index: self.invoke_step(row))
            button.pack(anchor="w", padx=7, pady=(0, 3))
            self.step_widgets.append({"card": card, "title": title, "badge": badge, "detail": detail, "button": button})
        self.interpretation = ttk.Label(self.body, text="", style="Card.TLabel", foreground=colors["muted"], font=(font, -11), justify="left", wraplength=1000)
        self.interpretation.pack(fill="x", pady=(3, 0))
        self._resize_width = None
        self.bind("<Configure>", self._resize)
        self.update_context("signal", {})
        if not compact:
            self.toggle_button.configure(font=(font, 10), padx=10, pady=6)
            self.example_button.configure(font=(font, 10), padx=10, pady=6)
            self.heading.configure(font=(font, 10))
            topic.configure(font=(font, 10))
            for widgets in self.step_widgets:
                widgets["title"].configure(font=(font, 10, "bold"))
                widgets["badge"].configure(font=(font, 9))
                widgets["detail"].configure(font=(font, 10), height=3)
                widgets["button"].configure(font=(font, 10), padx=10, pady=6)
            self.interpretation.configure(font=(font, 9))

    def _button(self, parent, text, command, accent=False):
        return tk.Button(parent, text=text, command=command, bg=self.colors["accent"] if accent else self.colors["card"],
                         fg=self.colors["ink"], activebackground=self.colors["accent_hover"], activeforeground=self.colors["ink"],
                         disabledforeground=self.colors["disabled"], relief="solid", bd=1, highlightthickness=0,
                         padx=7, pady=1, font=(self.font, -12), cursor="hand2")

    def update_context(self, page, state):
        if page not in ("debug", "signal", "data", "sim", "review", "overview"):
            raise ValueError("未知的操作指引页面。")
        state = dict(state or {})
        if page == self.page and state == self.context and self.content is not None:
            return False
        self.page, self.context = page, state
        self._render()
        return True

    def _render(self):
        selected = self.TOPICS.get(self.topic.get()) or self.page
        content = guidance_for(selected, self.context)
        if content == self.content:
            return
        self.content = content
        self.heading.configure(text=content.title)
        for widgets, step in zip(self.step_widgets, content.steps):
            status, color = {"done": ("完成", self.colors["green"]), "current": ("当前", self.colors["ink"]),
                             "blocked": ("先补全", self.colors["orange"])}[step.state]
            widgets["title"].configure(text=step.title)
            widgets["badge"].configure(text=status, fg=color)
            widgets["detail"].configure(text=step.detail)
            widgets["button"].configure(text=step.button, state="normal" if step.enabled else "disabled")
        self.interpretation.configure(text=content.reading + "  " + content.stopping)

    def _resize(self, event):
        if event.widget is not self or event.width == self._resize_width:
            return
        width = max(80, (event.width - 58) // 3)
        for widgets in self.step_widgets:
            widgets["detail"].configure(wraplength=width)
        self.interpretation.configure(wraplength=max(100, event.width - 24))
        self._resize_width = event.width

    def set_expanded(self, expanded):
        self.expanded = bool(expanded)
        self.toggle_button.configure(text=("▾" if self.expanded else "▸") + " 使用说明 / 当前任务")
        if self.expanded:
            self.body.pack(fill="x")
        else:
            self.body.pack_forget()

    def toggle(self):
        self.set_expanded(not self.expanded)

    def overview(self, topic="overview"):
        label = next((label for label, key in self.TOPICS.items() if key == topic), None)
        if label is None:
            raise ValueError("未知的指引主题。")
        self.topic.set(label)
        self._render()
        self.set_expanded(True)

    def invoke_step(self, index):
        step = self.content.steps[index]
        if step.enabled:
            self.dispatch(step.action)

    def dispatch(self, action):
        if action not in ACTION_KEYS:
            raise ValueError("未知的指引操作。")
        self.on_action(action)
