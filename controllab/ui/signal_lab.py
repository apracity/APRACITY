from __future__ import annotations

import copy
import csv
import json
import math
import tkinter as tk
from pathlib import Path
from controllab.core.sample_metadata import validate_sequence, validate_transport_stats
from tkinter import filedialog, messagebox, ttk

from controllab.ui.loading import LatestCalculation, LoadingProgress
from controllab.ui.parameter_slider import NumericInput, SliderRange
from controllab.ui.cached_notebook import CachedNotebook

import numpy as np

from controllab.core.control_core import read_csv
from controllab.core.data_analysis import ALGORITHMS, DEFAULT_PARAMS, demo_data, process_signal
from controllab.core.parameter_adjust import adjust_numeric_text, validate_numeric_step
from controllab.core.channel_calibration import validate_channel_metadata


PARAMETERS = {
    "raw": [],
    "moving_average": [("window", "窗口 / 点", 1, 101, 1, False)],
    "median": [("window", "窗口 / 点（奇数）", 3, 101, 2, False)],
    "lowpass": [("cutoff", "截止频率 / Hz", 0.05, 40, 0.05, False)],
    "butterworth": [("cutoff", "截止频率 / Hz", 0.05, 40, 0.05, False)],
    "notch": [("center", "干扰中心 / Hz", 0.05, 90, 0.05, False), ("quality", "品质因数 Q", 1, 100, 0.5, False)],
    "savgol": [("window", "窗口 / 点（奇数）", 5, 101, 2, False), ("polyorder", "局部多项式阶数", 1, 4, 1, False)],
    "kalman": [("q", "每秒过程方差 Q", -8, 1, 0.1, True), ("r", "测量方差 R", -8, 2, 0.1, True)],
    "detrend": [("degree", "趋势多项式阶数", 0, 3, 1, False)],
}

GUIDANCE = {
    "raw": "先观察原始信号：有缓慢趋势、随机噪声、尖峰，还是某个固定频率的干扰？选择算法前先看右侧频谱。",
    "moving_average": "窗口越大，曲线通常越平滑，也越容易出现延迟和细节丢失。采用因果平均，前几项使用已有样本。",
    "median": "居中窗口／离线处理，使用前后样本，不是设备实时因果滤波。适合孤立尖峰；大窗口也可能改变真实窄脉冲，先从 5～11 点比较。",
    "lowpass": "截止频率越低，高频变化压得越多，跟踪也会更慢。一阶递推适合边采集边处理，先试 5 Hz。",
    "butterworth": "二阶低通比一阶低通衰减更快，同时会引入相位延迟。改变截止频率，观察频谱和波形一起变化。",
    "notch": "先在频谱找到干扰峰，再把中心频率对准它。Q 越大，抑制带越窄；中心选错时效果会很弱。",
    "savgol": "用局部多项式保留曲线形状，适合离线数据分析。窗口越大越平滑，阶数过高可能保留更多噪声；使用前后样本。",
    "kalman": "一维随机游走模型。Q 是每秒过程方差，R 是单次测量方差。Q 大：更愿意追随变化；R 大：曲线通常更稳。它们不是 LQR 的代价权重。",
    "detrend": "整段窗口／离线拟合。0 阶去均值，1 阶去直线趋势；加入新样本会改变整个窗口。处理后不再保留绝对水平，适合观察波动。",
}


class SignalLab(ttk.Frame):
    def __init__(self, parent, plot_class, scroll_class, colors, font, status, on_identify=None, on_health=None):
        super().__init__(parent)
        self.plot_class, self.colors, self.font = plot_class, colors, font
        self.status = status
        self.on_identify = on_identify
        self.on_health = on_health
        self.dataset = self.result = None
        self.pending = None
        self.page_visible = True
        self.calculation = LatestCalculation(self, self._analysis_finished)
        self.fourier_lab = None
        self.spectral_lab = None
        self.active_channel = tk.StringVar(value="")
        self._fourier_publishing = False
        self.last_fourier_processing = None
        self._scroll_class = scroll_class
        self.values, self.scales = {}, {}
        self._parameter_cache = {}
        self._step_cache = {}
        self.step_values, self.step_buttons = {}, {}
        self._scale_specs, self._scale_programmatic = {}, {}
        self.algorithm = tk.StringVar(value=ALGORITHMS["lowpass"])
        self.name = tk.StringVar(value="")
        self.feedback = tk.StringVar(value="")
        self.stats_text = tk.StringVar(value="")
        self.auto = tk.BooleanVar(value=True)
        self.channel_bar = ttk.Frame(self)
        ttk.Label(self.channel_bar, text="当前分析通道").pack(side="left")
        self.channel_box = ttk.Combobox(self.channel_bar, textvariable=self.active_channel, state="readonly", width=8)
        self.channel_box.pack(side="left", padx=5)
        self.channel_box.bind("<<ComboboxSelected>>", lambda event: self.select_channel())
        self.channel_note = ttk.Label(self.channel_bar, text="切换轴将从保留的原始六轴记录重新分析。")
        self.channel_note.pack(side="left", padx=5)
        toolbar = ttk.Frame(self)
        toolbar.pack(fill="x", pady=(0, 12))
        ttk.Button(toolbar, text="导入数据", style="Accent.TButton", command=self.import_data).pack(side="left")
        advanced = ttk.Menubutton(toolbar, text="分析工具")
        advanced.pack(side="left", padx=8)
        self.analysis_menu = tk.Menu(advanced, tearoff=False)
        for label, action in (("傅里叶实验", self.open_fourier), ("频谱与噪声", self.open_spectral),
                              ("算法说明", self.show_details), ("载入演示", self.load_demo),
                              ("导出曲线与参数", self.export_data)):
            self.analysis_menu.add_command(label=label, command=action)
        advanced.configure(menu=self.analysis_menu)
        self.identify_button = ttk.Button(toolbar, text="下一步：模型辨识", command=self.send_to_identification,
                                         state="normal" if on_identify is not None else "disabled")
        self.identify_button.pack(side="right", padx=(8, 0))
        self.loading = LoadingProgress(toolbar)
        ttk.Label(toolbar, textvariable=self.name, foreground=colors["muted"], font=(font, 9)).pack(side="left", padx=8)
        self.import_panel = ttk.Frame(self, style="Panel.TFrame", padding=14)
        self.import_error = tk.StringVar(value="")
        # Kept as an alias for integrations that inspected the old import panel.
        # This is an inline Frame and never creates a window or acquires a grab.
        self.import_dialog = self.import_panel
        content = self.content = ttk.Frame(self)
        content.pack(fill="both", expand=True)
        left = ttk.Frame(content, style="Panel.TFrame", width=300)
        left.pack(side="left", fill="y", padx=(0, 16))
        left.pack_propagate(False)
        tk.Frame(left, background=colors["accent"], height=4).pack(fill="x", padx=1, pady=(1, 0))
        scroll = scroll_class(left)
        scroll.pack(fill="both", expand=True)
        panel = scroll.inner
        heading = ttk.Frame(panel, style="Card.TFrame")
        heading.pack(fill="x", pady=(10, 10))
        ttk.Label(heading, text="选择处理算法", style="Card.TLabel", font=(font, 12, "bold")).pack(side="left")
        box = ttk.Combobox(panel, values=list(ALGORITHMS.values()), textvariable=self.algorithm, state="readonly")
        box.pack(fill="x")
        box.bind("<<ComboboxSelected>>", lambda e: self.rebuild_parameters(background=True))
        self.param_panel = ttk.Frame(panel, style="Card.TFrame")
        self.param_panel.pack(fill="x", pady=8)
        explanation_panel = tk.Frame(panel, background=colors["field"], highlightbackground=colors["line"], highlightthickness=1)
        explanation_panel.pack(fill="x", pady=(8, 18))
        tk.Frame(explanation_panel, background=colors["focus"], width=3).pack(side="left", fill="y")
        self.explanation = ttk.Label(explanation_panel, text="", style="Muted.TLabel", background=colors["field"],
                                     wraplength=220, justify="left", padding=(10, 10))
        self.explanation.pack(fill="x", expand=True)
        ttk.Checkbutton(panel, text="拖动参数后自动计算", variable=self.auto).pack(anchor="w", pady=5)
        ttk.Button(panel, text="应用算法", style="Accent.TButton",
                   command=lambda: self.apply(background=True)).pack(fill="x", pady=(5, 18))
        ttk.Separator(panel).pack(fill="x")
        statistics_heading = ttk.Frame(panel, style="Card.TFrame")
        statistics_heading.pack(fill="x", pady=(16, 10))
        ttk.Label(statistics_heading, text="02", foreground=colors["muted"], style="Card.TLabel",
                  font=("Consolas", 10, "bold")).pack(side="left", padx=(0, 8))
        ttk.Label(statistics_heading, text="处理前 / 后", style="Card.TLabel", font=(font, 11, "bold")).pack(side="left")
        ttk.Label(panel, textvariable=self.stats_text, style="Card.TLabel", foreground=colors["ink"],
                  font=("Consolas", 10), wraplength=248, justify="left").pack(fill="x", pady=(0, 16))
        ttk.Label(panel, text="没有参考真值时，平滑程度不能当作准确度。小残差也不代表处理正确。", style="Muted.TLabel", wraplength=248).pack(fill="x", pady=(0, 15))
        right = ttk.Frame(content)
        right.pack(side="left", fill="both", expand=True)
        self.time_plot = plot_class(right, "原始与处理后", "原始信号单位", height=340, include_zero=False)
        self.time_plot.pack(fill="both", expand=True, pady=(0, 12))
        lower = CachedNotebook(right)
        lower.pack(fill="both", expand=True)
        frequency_frame, residual_frame = ttk.Frame(lower), ttk.Frame(lower)
        lower.add(frequency_frame, text="频谱：哪些频率被改变")
        lower.add(residual_frame, text="残差：哪些成分被移除")
        self.spectrum_plot = plot_class(frequency_frame, "单边幅度谱", "幅值 · 横轴 Hz", x_name="f", x_unit="Hz", height=230)
        self.spectrum_plot.pack(fill="both", expand=True)
        self.residual_plot = plot_class(residual_frame, "原始 − 处理后", "原始信号单位", height=230, include_zero=False)
        self.residual_plot.pack(fill="both", expand=True)
        ttk.Label(right, textvariable=self.feedback, foreground=colors["muted"], wraplength=850, font=(font, 9)).pack(fill="x", pady=(12, 0))
        self.load_demo()

    def open_fourier(self):
        if self.spectral_lab is not None:
            self.spectral_lab.place_forget()
        if self.fourier_lab is None:
            from controllab.ui.fourier_ui import FourierLab
            self.fourier_lab = FourierLab(self, self.plot_class, self._scroll_class, self.colors, self.font,
                                         lambda: self.dataset,
                                         self.receive_fourier_synthetic, self.close_fourier,
                                         send_result=self.receive_fourier_result)
            from controllab.ui.navigation_focus import register_embedded_overlay
            register_embedded_overlay(self, self.fourier_lab)
        from controllab.ui.navigation_focus import register_embedded_overlay
        register_embedded_overlay(self, self.fourier_lab)
        self.fourier_lab.place(x=0, y=0, relwidth=1, relheight=1)
        self.fourier_lab.tkraise()
        self.fourier_lab.set_active(True)
        self.fourier_lab.tabs.focus_set()

    def open_spectral(self):
        if self.spectral_lab is None:
            from controllab.ui.spectral_lab import SpectralLab
            self.spectral_lab = SpectralLab(self, self.plot_class, self.colors, self.font,
                                             lambda: self.dataset, self.close_spectral)
            from controllab.ui.navigation_focus import register_embedded_overlay
            register_embedded_overlay(self, self.spectral_lab)
        if self.fourier_lab is not None:
            self.fourier_lab.set_active(False)
            self.fourier_lab.place_forget()
        from controllab.ui.navigation_focus import register_embedded_overlay
        register_embedded_overlay(self, self.spectral_lab)
        self.spectral_lab.place(x=0, y=0, relwidth=1, relheight=1)
        self.spectral_lab.tkraise()
        self.spectral_lab.refresh()

    def close_spectral(self):
        if self.spectral_lab is not None:
            self.spectral_lab.place_forget()

    def receive_fourier_synthetic(self, t, y):
        self._fourier_publishing = True
        try:
            self.set_data(t, y, name="傅里叶合成（模拟）")
        finally:
            self._fourier_publishing = False

    def receive_fourier_result(self, data):
        self._fourier_publishing = True
        try:
            self.algorithm.set(ALGORITHMS["raw"])
            self.set_data(data["t"], data["signal"], truth=data.get("truth"), name=data["name"],
                          u=data.get("u"), r=data.get("r"), seq=data.get("seq"),
                          transport_stats=data.get("transport_stats"),
                          **{key: data.get(key) for key in ("channels", "channel_units", "active_channel", "calibration")})
            self.last_fourier_processing = copy.deepcopy(data.get("fourier_processing"))
        finally:
            self._fourier_publishing = False
        self.status.set("离线结果已送入数据处理，已选原始数据避免重复滤波；可保存或继续辨识，设备参数未修改。")

    def close_fourier(self):
        if self.fourier_lab is not None:
            self.fourier_lab.set_active(False)
            self.fourier_lab.place_forget()

    def fourier_page_visible(self, visible):
        self.page_visible = visible
        if not visible:
            self.loading.finish()
        if self.fourier_lab is not None:
            self.fourier_lab.set_active(bool(visible and self.fourier_lab.winfo_manager()))

    def key(self):
        return next(k for k, label in ALGORITHMS.items() if label == self.algorithm.get())

    def load_demo(self):
        data = demo_data()
        self.set_data(data["t"], data["signal"], data["truth"], "演示：带随机噪声、尖峰和周期干扰")

    def set_data(self, t, signal, truth=None, name="导入记录", u=None, r=None, live=False, seq=None, transport_stats=None,
                 channels=None, channel_units=None, active_channel=None, calibration=None):
        # Validate every column before committing: a rejected snapshot must not
        # replace the last usable experiment or its processed result.
        try:
            t, signal = list(t), list(signal)
            truth = None if truth is None else list(truth)
        except TypeError:
            raise ValueError("时间、信号与参考真值必须为数值序列。") from None
        raw_result = process_signal(t, signal, "raw", truth=truth)
        times = [float(value) for value in t]
        values = [float(value) for value in signal]
        actual_truth = None if truth is None else [float(value) for value in truth]
        actual_u = self._validate_optional_column(u, len(times), "实际施加输入 u")
        target_r = self._validate_optional_column(r, len(times), "目标值 r")
        sequence = validate_sequence(seq, len(times))
        transport_stats = validate_transport_stats(transport_stats)
        channel_metadata = validate_channel_metadata(channels, channel_units, active_channel, calibration, len(times))
        origin = times[0]
        self.dataset = {"t": [value-origin for value in times], "signal": values,
                        "truth": actual_truth, "u": actual_u, "r": target_r,
                        "name": str(name), "live": bool(live)}
        self.last_fourier_processing = None
        if channel_metadata["channels"] is not None:
            self.dataset.update(channel_metadata)
            self.active_channel.set(channel_metadata["active_channel"])
            self.channel_box.configure(values=list(channel_metadata["channels"]))
            unit = channel_metadata["channel_units"][channel_metadata["active_channel"]]
            self.channel_note.configure(text=f"单位 {unit}；切换轴从保留的原始数据及零偏设置重新分析。")
            self.channel_bar.pack(fill="x", pady=3, before=self.content)
        else:
            self.channel_bar.pack_forget()
            self.active_channel.set("")
        if sequence is not None:
            self.dataset["seq"] = sequence
        if transport_stats is not None:
            self.dataset["transport_stats"] = transport_stats
        self.result = None
        self.dataset_name = str(name)
        fs = (len(times)-1)/(times[-1]-times[0])
        self.name.set(f"{str(name)[:30]}  ·  {len(times):,} 点  ·  约 {fs:.3g} Hz")
        if live and self.values.keys() == {spec[0] for spec in PARAMETERS[self.key()]}:
            # Do not recreate Entry / Scale widgets on each serial snapshot:
            # this preserves focus, cursor position and exact coefficient text.
            self._refresh_parameter_bounds()
            success = self.apply(quiet=True)
        else:
            success = self.rebuild_parameters()
        if not success:
            self._show_unprocessed(raw_result)
        if self.fourier_lab is not None and not self._fourier_publishing:
            self.fourier_lab.recording_changed(live=live)
        if self.spectral_lab is not None and self.spectral_lab.winfo_manager():
            if live:
                self.spectral_lab.note.set(f"有新采集快照 {len(times):,} 点。频谱页仍为上次分析，请点“读取当前记录”刷新。")
            else:
                self.spectral_lab.refresh()
        return success

    def select_channel(self):
        data = self.dataset
        axis = self.active_channel.get()
        if not data or axis not in data.get("channels", {}):
            return False
        calibration = data.get("calibration") or {}
        offset = calibration.get("offsets", {}).get(axis, 0.)
        signal = [value-offset for value in data["channels"][axis]]
        self.set_data(data["t"], signal, name=data["name"], u=data.get("u"), r=data.get("r"),
                      seq=data.get("seq"), transport_stats=data.get("transport_stats"), channels=data["channels"],
                      channel_units=data["channel_units"], active_channel=axis, calibration=data.get("calibration"))
        self.status.set(f"正在分析 {axis}，原始六轴数据已保留；当前轴零偏 {offset:.6g}。")
        return True

    @staticmethod
    def _validate_optional_column(values, count, label):
        if values is None:
            return None
        try:
            values = list(values)
            if len(values) != count:
                raise ValueError(f"{label} 必须与信号长度相同。")
            array = np.asarray(values)
            if array.ndim != 1 or np.iscomplexobj(array):
                raise ValueError(f"{label} 必须为一维实数序列。")
            numbers = [float(value) for value in values]
        except (TypeError, OverflowError):
            raise ValueError(f"{label} 必须为一维实数序列。") from None
        except ValueError:
            raise ValueError(f"{label} 必须为与信号等长的一维数值序列。") from None
        if not all(math.isfinite(value) and abs(value) <= 1e100 for value in numbers):
            raise ValueError(f"{label} 含非有限数或数量级过大的值。")
        return numbers

    def _show_unprocessed(self, raw_result):
        data, color = self.dataset, self.colors
        self.time_plot.set_data([("原始 · 虚线", color["orange"], data["t"], data["signal"], True)])
        self.spectrum_plot.set_data([("原始频谱 · 虚线", color["orange"], raw_result.frequencies,
                                     raw_result.raw_spectrum, True)])
        self.residual_plot.set_data([])
        self.stats_text.set("新数据已载入。\n\n请修正参数后重新应用，当前未生成处理后数据。")

    def _parameter_bounds(self, param, low, high, resolution):
        fs = (len(self.dataset["t"])-1)/self.dataset["t"][-1] if self.dataset else 200
        if param in ("cutoff", "center"):
            high = fs * 0.45
            low = max(fs*1e-6, min(0.05, high / 100))
            resolution = (high-low)/500
        elif param == "window":
            max_window = min(101, len(self.dataset["t"]) if self.dataset else 101)
            high = max_window if max_window % 2 else max_window-1
            low = min(low, high)
        return low, high, resolution

    def _refresh_parameter_bounds(self):
        for param, _label, low, high, resolution, logarithmic in PARAMETERS[self.key()]:
            low, high, resolution = self._parameter_bounds(param, low, high, resolution)
            old_low, old_high, _ = self._scale_specs[param]
            old_resolution = float(self.scales[param].cget("resolution"))
            if all(math.isclose(old, new, rel_tol=1e-9, abs_tol=1e-12) for old, new in
                   ((old_low, low), (old_high, high), (old_resolution, resolution))):
                continue
            self._scale_specs[param] = (low, high, logarithmic)
            self.scales[param].configure(from_=low, to=high, resolution=resolution)
            # configure() may adjust the thumb and invoke its command at idle.
            # Register it even when the coefficient is outside the edit range.
            self._scale_programmatic[param] = float(self.scales[param].get())
            self._sync_scale(param)

    def rebuild_parameters(self, background=False):
        self._cancel_analysis()
        for child in self.param_panel.winfo_children():
            child.destroy()
        self.values, self.scales = {}, {}
        self.step_values, self.step_buttons = {}, {}
        self._scale_specs, self._scale_programmatic = {}, {}
        key = self.key()
        cached = self._parameter_cache.get(key, {})
        self.explanation.configure(text=GUIDANCE[key])
        fs = (len(self.dataset["t"])-1)/self.dataset["t"][-1] if self.dataset else 200
        for param, label, low, high, resolution, logarithmic in PARAMETERS[key]:
            low, high, resolution = self._parameter_bounds(param, low, high, resolution)
            value = DEFAULT_PARAMS[param]
            if param == "cutoff":
                value = min(5, fs * 0.1)
            elif param == "center":
                value = min(50, fs * 0.25)
            elif param == "window":
                value = min(value, high)
            if param in ("cutoff", "center"):
                value = max(low, min(high, value))
            if param in cached:
                value = cached[param]
                # A different record can change Nyquist or the maximum usable window.
                # Slider bounds are only a convenient editing range, not validation bounds.
                if param in ("cutoff", "center"):
                    minimum, maximum = fs * 1e-6, fs * (0.5 - 1e-8)
                    if not math.isfinite(value):
                        value = min(5.0 if param == "cutoff" else 50.0, fs * 0.1)
                    elif value < minimum or value > maximum:
                        value = max(minimum, min(maximum, value))
                elif param == "window":
                    value = min(value, len(self.dataset["t"]) if self.dataset else value)
                    if key in ("median", "savgol") and value % 2 == 0:
                        value -= 1
                elif param == "polyorder" and "window" in self.values:
                    value = min(value, float(self.values["window"].get())-1)
            row = ttk.Frame(self.param_panel, style="Card.TFrame")
            row.pack(fill="x", pady=(12, 3))
            ttk.Label(row, text=label, style="Card.TLabel").pack(side="left")
            var = tk.StringVar(value=str(value))
            self.values[param] = var
            entry = ttk.Entry(row, textvariable=var, width=10, justify="right")
            entry.pack(side="right")
            entry.bind("<KeyRelease>", lambda e: self.schedule())
            entry.bind("<Return>", lambda e: self.apply())
            slider_row = ttk.Frame(self.param_panel, style="Card.TFrame")
            slider_row.pack(fill="x", pady=(0, 3))
            minus = ttk.Button(slider_row, text="−", width=2,
                               command=lambda name=param: self.adjust_parameter(name, -1))
            minus.pack(side="left")
            scale = tk.Scale(slider_row, from_=low, to=high, resolution=resolution, orient="horizontal", showvalue=False,
                             bg=self.colors["card"], foreground=self.colors["ink"], highlightthickness=0,
                             troughcolor=self.colors["field"], activebackground=self.colors["focus"],
                             sliderrelief="flat", relief="flat", bd=0, sliderlength=22, width=13)
            scale.configure(command=lambda val, v=var, log=logarithmic, name=param: self.scale_changed(v, val, log, name))
            scale.pack(side="left", fill="x", expand=True, padx=5)
            plus = ttk.Button(slider_row, text="+", width=2,
                              command=lambda name=param: self.adjust_parameter(name, 1))
            plus.pack(side="right")
            self.step_buttons[param] = (minus, plus)
            scale.bind("<Left>", lambda event, name=param: self._step_key(name, -1))
            scale.bind("<Right>", lambda event, name=param: self._step_key(name, 1))
            step_row = ttk.Frame(self.param_panel, style="Card.TFrame")
            step_row.pack(fill="x", pady=(0, 8))
            ttk.Label(step_row, text="步进" + (" / 实际系数" if logarithmic else ""), style="Muted.TLabel").pack(side="left")
            default_step = ("2" if param == "window" and key in ("median", "savgol") else
                            "1" if param in ("window", "polyorder", "degree") else
                            "0.001" if param == "q" else "0.01" if param == "r" else
                            "0.5" if param == "quality" else "0.1")
            step_var = tk.StringVar(value=self._step_cache.get(key, {}).get(param, default_step))
            self.step_values[param] = step_var
            step_entry = ttk.Entry(step_row, textvariable=step_var, width=10, justify="right")
            step_entry.pack(side="right")
            step_var.trace_add("write", lambda *_args, algo=key, name=param, variable=step_var:
                               self._step_cache.setdefault(algo, {}).__setitem__(name, variable.get()))
            step_entry.bind("<Return>", lambda event, name=param: self.set_parameter_step(name, self.step_values[name].get()))
            step_entry.bind("<FocusOut>", lambda event, name=param: self.validate_parameter_step(name))
            self.scales[param] = scale
            self._scale_specs[param] = (low, high, logarithmic)
            var.trace_add("write", lambda *args, name=param: self._sync_scale(name))
            self._sync_scale(param)
        return self.apply(quiet=True, background=background)

    def parameter_limits(self, name):
        """Numerical algorithm limits, independent of the slider editing range."""
        key = self.key()
        n = len(self.dataset["t"]) if self.dataset else 101
        fs = (n-1) / self.dataset["t"][-1] if self.dataset else 200.0
        if name in ("cutoff", "center"):
            return {"minimum": fs*1e-6, "maximum": fs*(0.5-1e-8)}
        if name == "window":
            return {"minimum": 3 if key == "savgol" else 1, "maximum": min(1001, n),
                    "integer": True, "odd": key in ("median", "savgol")}
        if name == "polyorder":
            return {"minimum": 0, "maximum": 5, "integer": True}
        if name == "degree":
            return {"minimum": 0, "maximum": 3, "integer": True}
        if name == "quality":
            return {"minimum": 0.1, "maximum": 1e6}
        if name == "q":
            return {"minimum": 0, "maximum": 1e6}
        if name == "r":
            return {"minimum": 1e-12, "maximum": 1e6}
        raise ValueError("未知的数据处理参数。")

    def validate_parameter_step(self, name):
        try:
            limits = self.parameter_limits(name)
            validate_numeric_step(self.step_values[name].get(), integer=limits.get("integer", False),
                                  odd=limits.get("odd", False))
            return True
        except (KeyError, ValueError) as exc:
            self.feedback.set("步进未应用：" + str(exc))
            return False

    def set_parameter_step(self, name, step):
        try:
            if name not in self.step_values:
                raise ValueError("请先选择包含该参数的算法。")
            limits = self.parameter_limits(name)
            validate_numeric_step(step, integer=limits.get("integer", False), odd=limits.get("odd", False))
        except ValueError as exc:
            self.feedback.set("步进未应用：" + str(exc))
            return False
        self.step_values[name].set(str(step))
        self.feedback.set(f"{name} 步进已设为 {step}；两侧按钮按实际系数加减。")
        return True

    def _step_key(self, name, direction):
        self.adjust_parameter(name, direction)
        return "break"

    def adjust_parameter(self, name, direction):
        try:
            if name not in self.values or name not in self.step_values:
                raise ValueError("请先选择包含该参数的算法。")
            candidate = adjust_numeric_text(self.values[name].get(), self.step_values[name].get(), direction,
                                            **self.parameter_limits(name))
            params = self.current_params()
            params[name] = float(candidate)
            if self.dataset is not None:
                process_signal(self.dataset["t"], self.dataset["signal"], self.key(), params, self.dataset["truth"])
        except (ValueError, OverflowError) as exc:
            self.feedback.set("参数未调节：" + str(exc))
            self.status.set("参数保持原值；请检查步进、当前数值与算法范围。")
            return False
        self.values[name].set(candidate)
        if self.auto.get():
            self.apply(quiet=True)
        else:
            self.feedback.set(f"{name} = {candidate}；点击“应用算法”查看效果。")
        return True

    def _sync_scale(self, name):
        """Move the thumb without rounding or replacing the actual coefficient."""
        try:
            numeric = float(self.values[name].get())
        except (ValueError, KeyError):
            return
        if not math.isfinite(numeric):
            return
        low, high, logarithmic = self._scale_specs[name]
        position = math.log10(numeric) if logarithmic and numeric > 0 else low if logarithmic else numeric
        position = max(low, min(high, position))
        scale = self.scales[name]
        if scale.get() != position:
            scale.set(position)
            # Tk invokes Scale commands at idle; a synchronous flag would clear too soon.
            self._scale_programmatic[name] = float(scale.get())

    def scale_changed(self, var, value, logarithmic, name=None):
        if name in self._scale_programmatic:
            expected = self._scale_programmatic.pop(name)
            if math.isclose(float(value), expected, rel_tol=1e-9, abs_tol=1e-12):
                return
        numeric = 10**float(value) if logarithmic else float(value)
        if name == "window" and self.key() in ("median", "savgol"):
            high = int(self._scale_specs[name][1])
            numeric = min(int(numeric) | 1, high)
        var.set(f"{numeric:.5g}")
        self.schedule()

    def schedule(self):
        self._cancel_analysis()
        if self.auto.get():
            self.pending = self.after(240, self._run_auto_analysis)

    def _run_auto_analysis(self):
        self.pending = None
        if self.auto.get():
            self.apply(quiet=True, background=True)

    def _cancel_analysis(self):
        self.calculation.invalidate()
        self.loading.finish()
        if self.pending:
            self.after_cancel(self.pending)
            self.pending = None

    def current_params(self):
        result = {}
        for name, var in self.values.items():
            try:
                value = float(var.get())
            except ValueError:
                raise ValueError(f"请为 {name} 输入有效数值。") from None
            if not math.isfinite(value):
                raise ValueError(f"{name} 必须为有限数值。")
            result[name] = value
        return result

    def apply(self, quiet=False, background=False):
        self._cancel_analysis()
        if not self.dataset:
            return False
        try:
            params = self.current_params()
            data = self.dataset
            args = data["t"], data["signal"], self.key(), params, data["truth"]
            if background:
                self.feedback.set("正在分析当前记录…")
                if self.page_visible:
                    self.loading.begin()
                self.calculation.submit(process_signal, *args, context=(params, quiet))
                return True
            result = process_signal(*args)
        except (ValueError, OverflowError) as error:
            return self._analysis_error(error, quiet)
        return self._show_analysis(result, params)

    def _analysis_finished(self, context, result, error):
        self.loading.finish()
        params, quiet = context
        if error is not None:
            self._analysis_error(error, quiet)
        else:
            self._show_analysis(result, params)

    def _analysis_error(self, error, quiet):
        self.feedback.set("参数未应用：" + str(error))
        self.status.set("数据处理未完成：" + str(error))
        if not quiet:
            messagebox.showerror("请检查数据或参数", str(error), parent=self)
        return False

    def _show_analysis(self, result, params):
        self.result, self.applied_params = result, params
        self._parameter_cache[self.key()] = dict(params)
        data, color = self.dataset, self.colors
        # Draw dashed raw data last: coincident curves remain visible in the
        # dash gaps without offsetting either curve or changing the samples.
        lines = [("处理后 · 实线", color["blue"], data["t"], result.processed, False),
                 ("原始 · 虚线", color["orange"], data["t"], data["signal"], True)]
        if data["truth"] is not None:
            lines.append(("参考真值", color["purple"], data["t"], data["truth"], True))
        self.time_plot.set_data(lines)
        self.spectrum_plot.set_data([("处理后频谱 · 实线", color["blue"], result.frequencies, result.processed_spectrum, False),
                                     ("原始频谱 · 虚线", color["orange"], result.frequencies, result.raw_spectrum, True)])
        residual = [a-b for a,b in zip(data["signal"], result.processed)]
        self.residual_plot.set_data([("移除的成分", color["purple"], data["t"], residual, False)])
        stats = result.stats
        text = (f"均值  {stats['raw_mean']:.4g} / {stats['processed_mean']:.4g}\n\n"
                f"标准差  {stats['raw_std']:.4g} / {stats['processed_std']:.4g}\n\n"
                f"相邻变化标准差\n{stats['raw_roughness']:.4g} / {stats['processed_roughness']:.4g}\n\n"
                f"残差 RMS  {stats['residual_rms']:.4g}")
        if "rmse_processed" in stats:
            text += f"\n\n对参考真值的 RMSE\n{stats['rmse_raw']:.4g} / {stats['rmse_processed']:.4g}"
        else:
            text += "\n\n未提供真值：不计算准确度。"
        if "alpha_last" in stats:
            text += f"\n\n末次平滑权重 a\n{stats['alpha_last']:.5g}"
        elif "kalman_gain_last" in stats:
            text += f"\n\n末次卡尔曼增益 K\n{stats['kalman_gain_last']:.5g}"
        elif "bandwidth" in stats:
            text += f"\n\n近似抑制带宽\n{stats['bandwidth']:.5g} Hz"
        if stats.get("raw_constant"):
            text = "整段读数相同\n请用轻微运动检查读数更新。\n\n" + text
        self.stats_text.set(text)
        parameters = "，".join(f"{key}={value:g}" for key,value in params.items()) or "不修改样本"
        sampling = "时间非等间隔，频谱基于插值近似。" if stats["irregular"] else "频谱为单边幅度谱，保留直流分量。"
        if stats.get("raw_constant"):
            sampling = "整段读数相同，未观测到噪声变化；请检查运动时读数是否更新。零频峰为直流分量。"
        self.feedback.set(f"已应用 {ALGORITHMS[self.key()]}：{parameters}\n{sampling} 完整公式和处理约定见“算法说明”。")
        self.status.set("数据实验已更新  /  " + ALGORITHMS[self.key()])
        return True

    def show_details(self):
        if self.result is not None:
            params = "\n".join(f"{key} = {value:g}" for key,value in self.applied_params.items())
            messagebox.showinfo(ALGORITHMS[self.key()] + " · 算法说明", self.result.info + ("\n\n本次参数\n" + params if params else ""), parent=self)

    def send_to_identification(self):
        if self.on_identify is None or not self.apply():
            return False
        data = self.dataset
        payload = {"t": list(data["t"]), "signal": list(self.result.processed),
                   "raw_signal": list(data["signal"]), "name": self.dataset_name,
                   "processing": {"algorithm": self.key(), "parameters": dict(self.applied_params),
                                  "live": data["live"]}}
        if self.last_fourier_processing is not None:
            payload["processing"]["fourier_offline"] = copy.deepcopy(self.last_fourier_processing)
        for key in ("truth", "u", "r"):
            payload[key] = None if data[key] is None else list(data[key])
        self.on_identify(payload)
        return True

    def import_data(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[("数据文件", "*.csv *.tsv *.txt"), ("全部文件", "*.*")])
        if path:
            self.open_import(path)

    def open_import(self, path):
        try:
            headers, rows = read_csv(path)
        except (OSError, ValueError, UnicodeError) as exc:
            self.status.set("无法读取数据：" + str(exc))
            messagebox.showerror("无法读取数据", str(exc), parent=self)
            return False
        panel = self.import_panel
        for child in panel.winfo_children():
            child.destroy()
        self.import_error.set("")
        panel.pack(fill="x", pady=(0, 12), before=self.content)
        title = ttk.Frame(panel, style="Panel.TFrame")
        title.pack(fill="x", pady=(0, 10))
        ttk.Label(title, text="导入映射  /  " + Path(path).name, style="Card.TLabel",
                  font=(self.font, 11, "bold")).pack(side="left")
        ttk.Button(title, text="取消", command=self.cancel_import).pack(side="right")
        def guess(aliases, fallback):
            return next((h for a in aliases for h in headers if h.lower().strip() == a.lower()), fallback)
        time = tk.StringVar(value=guess(("time_s","timestamp_s","timestamp_ms","t_ms","time","t","时间"), "按采样率生成"))
        signal = tk.StringVar(value=guess(("signal","measured","output","value","y","selected_signal","raw","gz","speed_L"), headers[min(1,len(headers)-1)]))
        truth = tk.StringVar(value=guess(("truth","ground_truth"), "（无）"))
        actual_u = tk.StringVar(value=guess(("u","input","applied_input","control"), "（无）"))
        target_r = tk.StringVar(value=guess(("r","reference","setpoint","target"), "（无）"))
        sequence = tk.StringVar(value=guess(("seq", "sequence", "frame_seq", "序号"), "（无）"))
        mapping = ttk.Frame(panel, style="Panel.TFrame")
        mapping.pack(fill="x")
        for column in range(3):
            mapping.columnconfigure(column, weight=1)
        for index, (label, var, options) in enumerate((("时间列", time, ["按采样率生成"] + headers),
                ("测量输出 y", signal, headers), ("实际施加输入 u（可选）", actual_u, ["（无）"] + headers),
                ("目标值 r（可选）", target_r, ["（无）"] + headers),
                ("独立参考真值（可选）", truth, ["（无）"] + headers))):
            row = ttk.Frame(mapping, style="Panel.TFrame")
            row.grid(row=index//3, column=index%3, sticky="ew", padx=(0, 12), pady=4)
            ttk.Label(row, text=label, style="Card.TLabel").pack(anchor="w", pady=(0, 3))
            ttk.Combobox(row, textvariable=var, values=options, state="readonly", width=22).pack(fill="x")
        fs = tk.StringVar(value="100")
        row = ttk.Frame(mapping, style="Panel.TFrame")
        row.grid(row=1, column=2, sticky="ew", padx=(0, 12), pady=4)
        ttk.Label(row, text="无时间列时的采样率 / Hz", style="Card.TLabel").pack(anchor="w", pady=(0, 3))
        NumericInput(row, fs, SliderRange(.001, 1000000, bend=10), width=12).pack(fill="x")
        ms = tk.BooleanVar(value="ms" in time.get().lower())
        actions = ttk.Frame(panel, style="Panel.TFrame")
        actions.pack(fill="x", pady=(10, 0))
        ttk.Checkbutton(actions, text="时间列单位为毫秒", variable=ms).pack(side="left")
        ttk.Label(actions, text="采样序号（可选）", style="Card.TLabel").pack(side="left", padx=(12, 5))
        ttk.Combobox(actions, textvariable=sequence, values=["（无）"]+headers, width=15, state="readonly").pack(side="left")
        mapping_note = ("检测到六轴列：按加速度 m/s²、角速度 rad/s 导入；原始计数或 °/s 请先换算。原始六轴会保留，u/r 仍需单独映射。"
                        if all(axis in headers for axis in ("ax", "ay", "az", "gx", "gy", "gz")) else
                        "u 用于下一步模型辨识；r 只表示目标值，不作为真值。参考真值需来自独立可信测量。")
        ttk.Label(panel, text=mapping_note,
                  style="Muted.TLabel", wraplength=1000).pack(anchor="w", pady=(6, 0))
        ttk.Label(panel, textvariable=self.import_error, foreground=self.colors["orange"],
                  wraplength=1000).pack(anchor="w", pady=(3, 0))
        def accept():
            try:
                t, y, truth_values = self.map_rows(rows, time.get(), signal.get(), truth.get(), fs.get(), ms.get())
                u = self.map_optional_rows(rows, actual_u.get())
                r = self.map_optional_rows(rows, target_r.get())
                seq = self.map_optional_rows(rows, sequence.get())
                metadata = {}
                axes = ("ax", "ay", "az", "gx", "gy", "gz")
                if all(axis in headers for axis in axes):
                    metadata = {"channels": {axis: self.map_optional_rows(rows, axis) for axis in axes},
                                "active_channel": signal.get() if signal.get() in axes else rows[0].get("active_channel", "gz")}
                    for suffix in (".capture.json", ".analysis.json"):
                        companion = Path(path).with_suffix(suffix)
                        if companion.exists():
                            saved = json.loads(companion.read_text(encoding="utf-8-sig"))
                            metadata.update({key: saved[key] for key in ("channel_units", "active_channel", "calibration") if key in saved})
                            break
                    if signal.get() in axes:
                        metadata["active_channel"] = signal.get()
                        offset = (metadata.get("calibration") or {}).get("offsets", {}).get(signal.get(), 0.)
                        y = [value-offset for value in metadata["channels"][signal.get()]]
                self.set_data(t, y, truth_values, Path(path).name, u=u, r=r, seq=seq, **metadata)
                self.cancel_import()
                return True
            except (ValueError, TypeError, OSError) as exc:
                self.import_error.set("未导入：" + str(exc))
                self.status.set("数据导入未完成：" + str(exc))
                return False
        def inspect_mapping():
            try:
                t, y, truth_values = self.map_rows(rows, time.get(), signal.get(), truth.get(), fs.get(), ms.get())
                seq = validate_sequence(self.map_optional_rows(rows, sequence.get()), len(t))
                data = {"t": t, "signal": y, "truth": truth_values, "u": self.map_optional_rows(rows, actual_u.get()),
                        "r": self.map_optional_rows(rows, target_r.get()), "seq": seq,
                        "name": "导入前映射："+Path(path).name}
                return self.on_health(data)
            except (ValueError, TypeError, OSError) as exc:
                self.import_error.set("映射未体检："+str(exc))
                return False
        if self.on_health is not None:
            ttk.Button(actions, text="先体检原始映射", command=inspect_mapping).pack(side="left", padx=12)
            self.import_inspect = inspect_mapping
        ttk.Button(actions, text="导入并可视化", style="Accent.TButton", command=accept).pack(side="right")
        self.import_accept = accept
        self.import_vars = (time, signal, truth, fs, ms, actual_u, target_r, sequence)
        return True

    def cancel_import(self):
        self.import_panel.pack_forget()

    @staticmethod
    def map_optional_rows(rows, column):
        if column == "（无）" or column is None:
            return None
        values = []
        for index, row in enumerate(rows):
            try:
                value = float(row[column])
            except (ValueError, TypeError, KeyError):
                raise ValueError(f"第 {index+2} 行的 {column} 有空值或非数值。") from None
            if not math.isfinite(value):
                raise ValueError(f"第 {index+2} 行的 {column} 包含 NaN 或无穷大。")
            values.append(value)
        return values

    @staticmethod
    def map_rows(rows, time_col, signal_col, truth_col="（无）", sample_rate="100", milliseconds=False):
        generated = time_col == "按采样率生成"
        try:
            fs = float(sample_rate) if generated else 1
        except ValueError:
            raise ValueError("请输入正确的采样率。") from None
        if not math.isfinite(fs) or fs <= 0:
            raise ValueError("采样率必须为正的有限数值。")
        t, y, truth = [], [], None if truth_col == "（无）" else []
        for index, row in enumerate(rows):
            try:
                tv = index/fs if generated else float(row[time_col])/(1000 if milliseconds else 1)
                yv = float(row[signal_col])
                rv = float(row[truth_col]) if truth is not None else 0
            except (ValueError, TypeError, KeyError):
                raise ValueError(f"第 {index+2} 行有空值或非数值，请检查选择的列。") from None
            if not all(math.isfinite(v) for v in (tv,yv,rv)):
                raise ValueError(f"第 {index+2} 行包含 NaN 或无穷大。")
            t.append(tv)
            y.append(yv)
            if truth is not None:
                truth.append(rv)
        return t, y, truth

    def export_data(self):
        if not self.apply():
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv", initialfile="processed_signal.csv", filetypes=[("数据曲线", "*.csv")])
        if not path:
            return
        metadata = Path(path).with_suffix(".analysis.json")
        if metadata.exists() and not messagebox.askyesno("替换参数记录", "同名参数记录已经存在，是否替换？", parent=self):
            return
        try:
            data = self.dataset
            with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                extra_columns = [key for key in ("truth", "u", "r", "seq") if data.get(key) is not None]
                channel_names = list(data.get("channels", {}))
                writer.writerow(["time_s","raw","processed","residual"] + extra_columns + channel_names)
                for i, t in enumerate(data["t"]):
                    raw, processed = data["signal"][i], self.result.processed[i]
                    writer.writerow([t,raw,processed,raw-processed] + [data[key][i] for key in extra_columns] + [data["channels"][axis][i] for axis in channel_names])
            metadata.write_text(json.dumps({"source":self.dataset_name,"algorithm":self.key(),"parameters":self.applied_params,
                                           "description":self.result.info, "live_snapshot":data["live"],
                                           "columns":{"u":"实际施加输入", "r":"目标值，非参考真值", "truth":"独立参考真值（若提供）"},
                                           "exported_optional_columns":extra_columns,
                                           **{key: data[key] for key in ("channel_units", "active_channel", "calibration") if key in data}},ensure_ascii=False,indent=2),encoding="utf-8")
            self.status.set("已导出数据 CSV 与同名 .analysis.json 参数记录。")
        except OSError as exc:
            messagebox.showerror("未能完整导出", str(exc), parent=self)

    def save_parameters(self):
        if not self.apply():
            return
        path = filedialog.asksaveasfilename(parent=self,defaultextension=".json",initialfile="signal_parameters.json",filetypes=[("算法参数","*.json")])
        if path:
            try:
                Path(path).write_text(json.dumps({"algorithm":self.key(),"parameters":self.applied_params},ensure_ascii=False,indent=2),encoding="utf-8")
                self.status.set("数据处理参数已保存：" + path)
            except OSError as exc:
                messagebox.showerror("参数未保存",str(exc),parent=self)

    def load_parameters(self):
        path = filedialog.askopenfilename(parent=self,filetypes=[("算法参数","*.json")])
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
            if not isinstance(data,dict) or not isinstance(data.get("algorithm"),str) or data["algorithm"] not in ALGORITHMS:
                raise ValueError("请选择包含 algorithm 和 parameters 的算法参数文件。")
            params = data.get("parameters")
            if not isinstance(params,dict):
                raise ValueError("算法参数 parameters 必须是一个对象。")
            ds = self.dataset
            process_signal(ds["t"],ds["signal"],data["algorithm"],params,ds["truth"])
            self.algorithm.set(ALGORITHMS[data["algorithm"]])
            self.rebuild_parameters()
            self.update_idletasks()
            for key,var in self.values.items():
                if key in params:
                    var.set(str(params[key]))
            if self.apply():
                self.status.set("算法与参数已载入：" + path)
        except (OSError,ValueError,TypeError) as exc:
            messagebox.showerror("参数未载入",str(exc),parent=self)

    def shutdown(self):
        if self.fourier_lab is not None:
            self.fourier_lab.shutdown()
        self._cancel_analysis()
        self.calculation.close()
