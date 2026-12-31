from __future__ import annotations

import csv
import copy
import json
import math
import queue
import threading
import tkinter as tk
from dataclasses import asdict
from pathlib import Path
from tkinter import filedialog, ttk

from controllab.ui.parameter_slider import NumericInput, SliderRange
import numpy as np
from controllab.ui.cached_notebook import CachedNotebook

from controllab.core.control_core import CONTROLLERS, MODELS, SimulationCancelled, read_csv, step_onset
from controllab.core.experiment_design import excitation_plan
from controllab.core.model_identification import PHYSICAL_REPLAY_METHODS, TEXTBOOK_METHODS, identify_model
from controllab.core.model_validation import validate_independent
from controllab.core.textbook_identification import step_demo, sweep_demo
from controllab.ui.textbook_identification_ui import MeasuredFrequencyPanel, MotorModelPanel


class IdentificationPanel(ttk.Frame):
    METHODS = {
        "step_63": "一阶阶跃：63.2% 交点",
        "step_peak": "二阶阶跃：超调与首峰",
        "step": "一阶带时延：K / τ / L",
        "arx": "最小二乘 ARX：一阶",
        "auto": "自动比较：四类对象模型",
    }

    def __init__(self, parent, plot_class, colors, font, status, on_apply, on_import, on_tuning=None):
        super().__init__(parent)
        self.colors, self.status, self.on_apply = colors, status, on_apply
        self.dataset = self.result = self.fit_data = None
        self.validation_result = self.plan_result = None
        self._validation_rows = None
        self._validation_path = None
        self._validation_generation = 0
        self._validation_thread = None
        self._validation_results = queue.Queue()
        self._generation, self._closed = 0, False
        self._variable_traces = []
        self._fit_thread = None
        self._fit_cancel = None
        self._results = queue.Queue()
        self.method = tk.StringVar(value=self.METHODS["auto"])
        self.max_delay = tk.StringVar(value="10")
        self.start, self.end = tk.StringVar(), tk.StringVar()
        self.processed = tk.BooleanVar(value=False)
        self.open_loop = tk.BooleanVar(value=False)
        self.name = tk.StringVar(value="从「数据处理」送入记录；辨识必须含实际输入 u。")
        self.note = tk.StringVar(value="导入开环记录后，按响应形状选择一阶、二阶或带时延模型。")
        self.scores = tk.StringVar(value="回放误差 —     模型参数 —")
        self.recommendation = tk.StringVar(value="等待阶跃或多次激励记录。")
        self.application_note = tk.StringVar(value="先导入实际输入 u 与测量 y，再运行辨识。")
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 10))
        ttk.Button(bar, text="信号处理", command=on_import).pack(side="left")
        examples = ttk.Menubutton(bar, text="阶跃示例")
        menu = tk.Menu(examples, tearoff=False)
        for method in ("step_63", "step_peak", "step"):
            menu.add_command(label=self.METHODS[method], command=lambda key=method: self.load_step_demo(key))
        examples.configure(menu=menu)
        examples.pack(side="left", padx=8)
        ttk.Button(bar, text="多阶跃示例", command=self.load_demo).pack(side="left")
        self.transfer_button = ttk.Button(bar, text="用于控制设计", command=self.transfer, style="Accent.TButton", state="disabled")
        self.transfer_button.pack(side="right")
        self.auto_button = ttk.Button(bar, text="自动整定", command=on_tuning or (lambda: None), state="disabled")
        if on_tuning is not None:
            self.auto_button.pack(side="right", padx=8)
        ttk.Button(bar, text="导出辨识结果", command=self.export).pack(side="right", padx=8)
        ttk.Label(self, textvariable=self.name, foreground=colors["muted"]).pack(fill="x", pady=(0, 10))
        controls = ttk.Frame(self, style="Panel.TFrame", padding=12)
        controls.pack(fill="x", pady=(0, 10))
        row = ttk.Frame(controls, style="Card.TFrame")
        row.pack(fill="x")
        box = self.method_box = ttk.Combobox(row, values=list(self.METHODS.values()), textvariable=self.method, state="readonly", width=27)
        box.pack(side="left")
        box.bind("<<ComboboxSelected>>", self.change_method)
        self.delay_controls = ttk.Frame(row, style="Card.TFrame")
        self.delay_controls.pack(side="left", padx=(14, 0))
        ttk.Label(self.delay_controls, text="最大延迟 / 点", style="Card.TLabel").pack(side="left", padx=(0, 5))
        NumericInput(self.delay_controls, self.max_delay, SliderRange(0, 30, 1), width=5).pack(side="left")
        self.cancel_button = ttk.Button(row, text="取消", command=self.cancel, width=5, state="disabled")
        self.cancel_button.pack(side="right", padx=(8, 0))
        self.fit_button = ttk.Button(row, text="运行辨识", style="Accent.TButton", command=lambda: self.fit(background=True))
        self.fit_button.pack(side="right")
        options = ttk.Frame(controls, style="Card.TFrame")
        options.pack(fill="x", pady=(10, 0))
        self.interval_sliders = []
        for title, var in (("起点 / s", self.start), ("终点 / s", self.end)):
            ttk.Label(options, text=title, style="Card.TLabel").pack(side="left", padx=(0, 4))
            field = NumericInput(options, var, SliderRange(0, 1, .001))
            field.pack(side="left", padx=(0, 10))
            self.interval_sliders.append(field.slider)
        ttk.Checkbutton(options, text="使用处理后的 y", variable=self.processed, command=self.invalidate).pack(side="left")
        ttk.Checkbutton(options, text="开环 / 外部激励记录", variable=self.open_loop).pack(side="left", padx=10)
        self.score_label = ttk.Label(self, textvariable=self.scores, font=("Consolas", 11), foreground=colors["ink"])
        self.score_label.pack(fill="x", pady=(0, 10))
        self.recommendation_label = ttk.Label(self, textvariable=self.recommendation, foreground=colors["ink"], font=(font, 10, "bold"))
        self.recommendation_label.pack(fill="x", pady=(0, 5))
        self.note_label = ttk.Label(self, textvariable=self.application_note, wraplength=1030,
                                   foreground=colors["muted"], justify="left")
        self.note_label.pack(fill="x", pady=(0, 8))
        self.notebook = CachedNotebook(self)
        self.notebook.pack(fill="both", expand=True)
        motor, plots, frequency, comparison = (ttk.Frame(self.notebook) for _ in range(4))
        self._fit_panes = {str(plots), str(comparison)}
        self.plot_pane = plots
        self.frequency_pane = frequency
        self.notebook.add(motor, text="电机模型")
        self.notebook.add(plots, text="阶跃与回放")
        self.notebook.add(frequency, text="实测 Bode")
        self.motor_panel = MotorModelPanel(motor, plot_class, colors)
        self.motor_panel.pack(fill="both", expand=True)
        self.frequency_panel = MeasuredFrequencyPanel(
            frequency, colors, lambda: self.selected_data(raw=True), self.open_loop,
            self.start, self.end, self.load_sweep_demo,
        )
        self.frequency_panel.pack(fill="both", expand=True)
        self.interval_sliders.extend(self.frequency_panel.interval_sliders)
        plots.columnconfigure(0, weight=1)
        plots.rowconfigure(0, weight=3, minsize=120)
        plots.rowconfigure(1, weight=2, minsize=105)
        self.output_plot = plot_class(plots, "实测输出与模型回放", "设备定义单位", include_zero=False,
                                      selection_callback=self.select_range, height=300)
        self.output_plot.grid(row=0, column=0, sticky="nsew", pady=(0, 10))
        self.input_plot = plot_class(plots, "实际输入 u", "设备定义单位", height=170)
        self.input_plot.grid(row=1, column=0, sticky="nsew")
        self.input_plot.peer = self.output_plot
        self.output_plot.peer = self.input_plot
        table_frame = ttk.Frame(comparison)
        table_frame.pack(fill="both", expand=True, pady=(8, 6))
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        columns = ("model", "train", "validation", "r2", "parameters", "application")
        self.candidate_table = ttk.Treeview(table_frame, columns=columns, show="headings", height=4)
        for key, title, width in (("model", "候选对象", 150), ("train", "训练 RMSE", 105),
                ("validation", "验证 RMSE", 105), ("r2", "验证 R²", 90),
                ("parameters", "模型参数", 235), ("application", "应用判断", 280)):
            self.candidate_table.heading(key, text=title)
            self.candidate_table.column(key, width=width, minwidth=70, anchor="w", stretch=key in ("parameters", "application"))
        self.candidate_table.grid(row=0, column=0, sticky="nsew")
        vertical = ttk.Scrollbar(table_frame, orient="vertical", command=self.candidate_table.yview)
        vertical.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(table_frame, orient="horizontal", command=self.candidate_table.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self.candidate_table.configure(yscrollcommand=vertical.set, xscrollcommand=horizontal.set)
        self.candidate_table.bind("<<TreeviewSelect>>", self.show_candidate)
        details = ttk.Frame(comparison)
        details.pack(fill="both", expand=True, pady=(0, 5))
        details.rowconfigure(0, weight=1)
        details.columnconfigure(0, weight=1)
        self.detail_text = tk.Text(details, height=5, bg=colors["card"], fg=colors["ink"], relief="flat",
                                   wrap="word", font=(font, 9), state="disabled")
        self.detail_text.grid(row=0, column=0, sticky="nsew")
        detail_scroll = ttk.Scrollbar(details, orient="vertical", command=self.detail_text.yview)
        detail_scroll.grid(row=0, column=1, sticky="ns")
        self.detail_text.configure(yscrollcommand=detail_scroll.set)
        self.build_planning(plot_class)
        self.build_validation(plot_class)
        self.notebook.add(comparison, text="模型详情")
        self._fit_only = (controls, self.score_label, self.recommendation_label, self.note_label)
        self._fit_pack = {widget: widget.pack_info() for widget in self._fit_only}
        self.notebook.bind("<<NotebookTabChanged>>", self.show_fit_controls, add="+")
        self._candidates = []
        self.watch_variable(self.note, lambda *_: self.show_candidate())
        self.bind("<Configure>", self.resize_notes)
        for var in (self.max_delay, self.start, self.end, self.open_loop):
            self.watch_variable(var, lambda *_: self.invalidate(redraw=False))
        for var in (self.start, self.end, self.open_loop):
            self.watch_variable(var, self.frequency_panel.invalidate)
        self._poll_id = self.after(80, self.poll)
        self.show_fit_controls()

    def watch_variable(self, variable, callback):
        self._variable_traces.append((variable, variable.trace_add("write", callback)))

    def change_method(self, event=None):
        self.show_delay_controls()
        self.invalidate()

    def show_delay_controls(self):
        if self.method.get() in (self.METHODS["auto"], self.METHODS["arx"]):
            self.delay_controls.pack(side="left", padx=(14, 0))
        else:
            self.delay_controls.pack_forget()

    def show_fit_controls(self, event=None):
        fitting = self.notebook.select() in self._fit_panes
        for widget in self._fit_only:
            if fitting:
                widget.pack(**self._fit_pack[widget], before=self.notebook)
            else:
                widget.pack_forget()

    def resize_notes(self, event):
        for label in (self.note_label, self.plan_info_label, self.validation_info_label):
            label.configure(wraplength=max(350, event.width-20))

    def invalidate(self, *_, redraw=True):
        had_model = self.result is not None
        self._generation += 1
        if self._fit_cancel is not None:
            self._fit_cancel.set()
        self.result = self.fit_data = None
        self.clear_validation()
        self.transfer_button.configure(state="disabled")
        self.auto_button.configure(state="disabled")
        self.scores.set("参数或区间已修改，请重新辨识。")
        self.recommendation.set("等待新的模型回放结果。")
        self.application_note.set(self.method_instructions())
        self._candidates = []
        self.candidate_table.delete(*self.candidate_table.get_children())
        self.note.set(self.method_instructions())
        if self.dataset and (redraw or had_model):
            self.draw()

    def method_instructions(self):
        return {
            self.METHODS["step_63"]: "选取一个有前后稳态的开环阶跃，读取 63.2% 交点，随后核对同输入回放。",
            self.METHODS["step_peak"]: "选取含衰减超调的开环阶跃，用超调量和第一峰估计阻尼比和自然频率。",
            self.METHODS["step"]: "当起步有可见滞后，从 28.3% 和 63.2% 交点估计一阶时间常数和时延。",
            self.METHODS["arx"]: "对等间隔 u/y 做一阶最小二乘拟合，另用留出段核对回放。",
            self.METHODS["auto"]: "自动比较需要至少 60 点和多次输入变化；用另一份采集记录复核。",
        }.get(self.method.get(), "")

    def set_data(self, dataset):
        self.dataset = dict(dataset)
        self.processed.set(False)
        self.open_loop.set(False)
        inputs = dataset.get("u")
        if inputs is not None and self.method.get() in (self.METHODS["auto"], self.METHODS["step_63"], self.METHODS["step_peak"]):
            try:
                step_onset(inputs)
            except ValueError:
                self.method.set(self.METHODS["auto"])
            else:
                if self.method.get() == self.METHODS["auto"]:
                    self.method.set(self.METHODS["step_63"])
        self.show_delay_controls()
        self.notebook.select(self.plot_pane)
        limits = SliderRange(float(dataset["t"][0]), float(dataset["t"][-1]), .001)
        for slider in self.interval_sliders:
            slider.set_limits(limits)
        self.start.set(str(dataset["t"][0]))
        self.end.set(str(dataset["t"][-1]))
        self.invalidate()
        has_input = dataset.get("u") is not None
        self.name.set(f"{dataset.get('name', '采样记录')}  /  {len(dataset['t']):,} 点  /  " + ("含实际输入 u" if has_input else "缺少实际输入 u，请回「数据处理」映射输入列"))
        self.frequency_panel.set_record(dataset["t"])
        processing = dataset.get("processing")
        if isinstance(processing, dict) and processing.get("fourier_offline"):
            self.application_note.set("当前 y 是傅里叶离线重建，拟合不能代替原始记录验证；使用了未来样本，不代表设备实时滤波。去均值后请核对工作点与目标坐标。")
        self.note.set(self.method_instructions() + "\n用实测 u 与原始 y 核对。滚轮缩放、拖拽选区，双击恢复。"
                      "模型估计后，在独立复验页用另一组采样记录回放。")
        self.output_plot.reset_view()
        self.input_plot.reset_view()
        self.draw()

    def clear(self):
        self.dataset = self.result = self.fit_data = None
        self.invalidate()
        self.name.set("从「数据处理」送入记录；辨识必须含实际输入 u。")
        self.scores.set("训练误差 —     验证误差 —     模型参数 —")
        self.note.set("请先导入数据。目标 r 不能替代实际输入 u。")
        self.application_note.set("先导入实际输入 u 与测量 y，再运行辨识。")
        self.output_plot.set_data([])
        self.input_plot.set_data([])
        self.frequency_panel.clear()

    def select_range(self, bounds):
        self.start.set(f"{bounds[0]:.9g}")
        self.end.set(f"{bounds[1]:.9g}")

    def selected_data(self, *, raw=False):
        data = self.dataset
        if not data or data.get("u") is None:
            raise ValueError("辨识需要实际施加输入 u。请先在数据处理中选择输入列，或使用含 u 的串口记录。")
        start, end = float(self.start.get()), float(self.end.get())
        if not math.isfinite(start) or not math.isfinite(end) or start >= end:
            raise ValueError("请设置有限、递增的辨识时间区间。")
        indices = [i for i, t in enumerate(data["t"]) if start <= t <= end]
        if len(indices) < 30:
            raise ValueError("辨识区间至少需要 30 个采样点。")
        key = "signal" if self.processed.get() and not raw else "raw_signal"
        ys = data.get(key, data["signal"])
        return {"t": [data["t"][i] for i in indices], "u": [data["u"][i] for i in indices],
                "y": [ys[i] for i in indices]}

    def fit(self, background=False):
        if self._fit_thread is not None:
            self.status.set("模型辨识正在运行；请等待本次计算结束。")
            return False
        self.invalidate()
        try:
            record = self.selected_data()
            method = next(k for k, value in self.METHODS.items() if value == self.method.get())
            if method in TEXTBOOK_METHODS | {"step"} and not self.open_loop.get():
                raise ValueError("阶跃法需要开环输入阶跃和稳定平台。请核对记录后勾选开环实验。")
            if method == "auto" and len(record["t"]) < 60:
                raise ValueError("自动比较至少需要 60 个采样点，并包含多次输入变化。")
            delay = float(self.max_delay.get()) if method in ("auto", "arx") else 0.
            if not delay.is_integer() or not 0 <= delay <= 30:
                raise ValueError("最大延迟应为 0～30 之间的整数采样点。")
        except (ValueError, TypeError, KeyError, IndexError, StopIteration) as exc:
            self.note.set(str(exc))
            self.application_note.set("未开始：" + str(exc))
            self.status.set("辨识未开始：" + str(exc))
            return False
        self.notebook.select(self.plot_pane)
        generation = self._generation
        cancel = self._fit_cancel = threading.Event()
        self.cancel_button.configure(state="normal")
        self.application_note.set("正在估计参数并用实际输入 u 回放模型…")
        self.status.set("正在辨识模型…")
        def compute():
            try:
                return identify_model(record["t"], record["u"], record["y"], method=method,
                                      max_delay=int(delay), cancel_event=cancel), None
            except SimulationCancelled:
                return None, None
            except Exception as exc:
                return None, str(exc)
        if background:
            results = self._results

            def work():
                result, error = compute()
                results.put((generation, record, result, error))
            self.fit_button.configure(state="disabled")
            self._fit_thread = threading.Thread(target=work, daemon=True)
            self._fit_thread.start()
            return True
        result, error = compute()
        self.cancel_button.configure(state="disabled")
        self.accept_result(generation, record, result, error)
        return result is not None

    def poll(self):
        if self._closed:
            return
        try:
            while True:
                result = self._results.get_nowait()
                self._fit_thread = None
                self.fit_button.configure(state="normal")
                self.cancel_button.configure(state="disabled")
                self.accept_result(*result)
        except queue.Empty:
            pass
        try:
            while True:
                generation, result, error, name = self._validation_results.get_nowait()
                self._validation_thread = None
                self.validation_button.configure(state="normal")
                if generation == self._validation_generation:
                    if error:
                        self.validation_info.set("独立复验未完成："+error)
                    else:
                        self.accept_validation(result, name)
        except queue.Empty:
            pass
        self._poll_id = self.after(80, self.poll)

    def accept_result(self, generation, record, result, error):
        if generation != self._generation:
            return
        if error:
            self.note.set("辨识失败：" + error)
            self.application_note.set("不能应用：" + error)
            self.status.set("辨识失败：" + error)
            return
        if result is None:
            self.application_note.set("辨识已取消；控制参数未修改。")
            return
        self.result, self.fit_data = result, record
        self.clear_validation()
        stats = result.stats
        def number(key):
            value = stats.get(key)
            return "—" if value is None else f"{value:.4g}"
        if stats.get("method") in TEXTBOOK_METHODS:
            score = f"整段回放 RMSE {number('replay_rmse')}    回放 R² {number('replay_r2')}"
        elif stats.get("method") == "step":
            score = f"前段回放 RMSE {number('train_rmse')}    后段回放 RMSE {number('validation_rmse')}"
        else:
            score = f"训练 RMSE {number('train_rmse')}    留出 RMSE {number('validation_rmse')}"
        self.scores.set(score + "    " + self.model_parameters(result))
        warnings = []
        if self.processed.get():
            warnings.append("当前拟合的是处理后的信号，不能直接当作原始对象模型。")
        if not self.open_loop.get():
            warnings.append("含噪闭环数据的最小二乘估计可能有偏；建议用另一组激励记录复核。")
        reasons = self.application_reasons(result)
        config = getattr(result, "recommended_config", {}) or {}
        controller = config.get("controller", "pid")
        kind = MODELS.get(result.model_kind, result.model_kind)
        control_label = CONTROLLERS.get(controller, controller.upper())
        if config and controller == "pid":
            control_label = ("串级 PI（位置 / 速度）" if config.get("cascade") else
                             "PD" if config.get("kd", 0) > 0 and not config.get("ki", 0) else
                             "PID" if config.get("kd", 0) > 0 else "PI")
        if self.can_transfer(result):
            self.recommendation.set(f"选择对象：{kind}  /  建议控制器：{control_label}")
            self.application_note.set("可用于控制设计；先确认输入单位、执行限幅与回放效果。")
            warnings.append("转入控制的坐标与初始状态约定：" + str(stats.get("offset_semantics", "使用辨识输出偏置作为增量零点。")))
        else:
            self.recommendation.set(f"候选对象：{kind}  /  暂不自动应用")
            self.application_note.set("不能直接应用：" + "；".join(reasons or ["模型或验证条件未满足。请检查候选比较。"] ))
            warnings.extend(reasons)
        if result.model_kind != "first" and config:
            warnings.append("控制参数来自当前模型的闭环仿真，请先在控制调试中核查。")
        self.note.set(result.explanation + "\n" + " ".join(warnings))
        self.transfer_button.configure(state="normal" if self.can_transfer(result) else "disabled")
        self.auto_button.configure(state="normal" if self.can_transfer(result) and result.model_kind == "first"
                                   and result.stats.get("method") in ("arx", "auto") else "disabled")
        self.show_candidates(result)
        self.status.set("模型辨识完成；请检查同输入回放，再用新记录复验。")
        self.draw()

    def draw(self):
        data = self.dataset
        if not data:
            return
        ys = data["signal"] if self.processed.get() else data.get("raw_signal", data["signal"])
        series = [("辨识用 y", self.colors["blue"], data["t"], ys, False)]
        if self.result and self.fit_data:
            series.append(("模型回放", self.colors["orange"], self.fit_data["t"], self.result.fit_y, True))
            features = self.result.stats
            if "landmark_t_s" in features:
                x = features["landmark_t_s"]
                series.append((features["landmark_label"], self.colors["purple"], (x, x),
                               (features["output_initial"], features["landmark_y"]), True))
        self.output_plot.set_data(series)
        self.input_plot.set_data([("实际 u", self.colors["green"], data["t"], data["u"], False)] if data.get("u") is not None else [])

    def transfer(self):
        if self.result and self.can_transfer(self.result):
            return self.on_apply(self.result, self.fit_data, self.processed.get())
        self.status.set("当前模型暂不能应用，请查看模型详情。")
        return False

    @staticmethod
    def can_transfer(result):
        if not result.transferable or result.stats.get("ambiguous", False):
            return False
        return (result.stats.get("method") not in PHYSICAL_REPLAY_METHODS
                or bool(getattr(result, "recommended_config", {})))

    @staticmethod
    def model_parameters(model):
        def field(name):
            return model.get(name) if isinstance(model, dict) else getattr(model, name, None)
        values = []
        for key, label, suffix in (("gain", "K", ""), ("tau", "τ", "s"), ("wn", "ωn", "rad/s"),
                                   ("zeta", "ζ", ""), ("delay", "L", "s")):
            value = field(key)
            if value is not None:
                values.append(f"{label} {value:.4g}{suffix}")
        if not values:
            for key in ("a", "b"):
                value = field(key)
                if value is not None:
                    values.append(f"{key} {value:.4g}")
        return "  ".join(values) or "参数不可用"

    @staticmethod
    def application_reasons(result):
        reasons = list(result.stats.get("rejection_reasons", []) or [])
        if result.stats.get("ambiguous"):
            reasons.insert(0, "候选模型误差接近，现有数据不足以可靠区分。")
        if (result.stats.get("method") in PHYSICAL_REPLAY_METHODS and result.transferable
                and not getattr(result, "recommended_config", {})):
            reasons.append("尚未得到可验证的控制参数配置。")
        if not result.transferable and not reasons:
            reasons.append("模型映射、输入激励或回放误差未通过检查。")
        return list(dict.fromkeys(str(reason) for reason in reasons))

    def show_candidates(self, result):
        stats = result.stats
        textbook = stats.get("method") in TEXTBOOK_METHODS
        step = stats.get("method") == "step"
        titles = (("整段回放 RMSE", "峰值误差 %", "回放 R²") if textbook else
                  ("前段回放 RMSE", "后段回放 RMSE", "后段回放 R²") if step else
                  ("训练 RMSE", "留出 RMSE", "留出 R²"))
        for key, title in zip(("train", "validation", "r2"), titles):
            self.candidate_table.heading(key, text=title)
        self._candidates = list(getattr(result, "candidates", []) or [])
        if not self._candidates:
            self._candidates = [{"model_kind": result.model_kind, "label": MODELS.get(result.model_kind, result.model_kind),
                "gain": result.gain, "tau": result.tau, "delay": result.delay, "wn": result.wn, "zeta": result.zeta,
                "train_rmse": stats.get("train_rmse"), "validation_rmse": stats.get("validation_rmse"),
                "validation_r2": stats.get("validation_r2"), "replay_rmse": stats.get("replay_rmse"),
                "replay_r2": stats.get("replay_r2"), "peak_error_percent": stats.get("peak_error_percent"),
                "transferable": result.transferable,
                "rejection_reason": "；".join(self.application_reasons(result))}]
        self.candidate_table.delete(*self.candidate_table.get_children())
        def fmt(value):
            return "—" if value is None else f"{value:.4g}"
        fields = ("replay_rmse", "peak_error_percent", "replay_r2") if textbook else ("train_rmse", "validation_rmse", "validation_r2")
        for index, candidate in enumerate(self._candidates):
            state = ("拟合通过" if candidate.get("transferable") else
                     candidate.get("rejection_reason") or "仅供比较，需补充验证")
            if candidate.get("model_kind") == result.model_kind:
                state = "当前选择 / " + state
            self.candidate_table.insert("", "end", iid=str(index), values=(
                candidate.get("label", MODELS.get(candidate.get("model_kind"), candidate.get("model_kind", "候选"))),
                *(fmt(candidate.get(key)) for key in fields), self.model_parameters(candidate), state))
        self.show_candidate()

    def show_candidate(self, event=None):
        text = self.note.get()
        selected = self.candidate_table.selection()
        if selected:
            candidate = self._candidates[int(selected[0])]
            text += "\n\n当前候选\n" + json.dumps(candidate, ensure_ascii=False, indent=2)
        self.detail_text.configure(state="normal")
        self.detail_text.delete("1.0", "end")
        self.detail_text.insert("1.0", text)
        self.detail_text.configure(state="disabled")

    def build_planning(self, plot_class):
        pane = ttk.Frame(self.notebook)
        self.notebook.insert(1, pane, text="实验输入规划")
        self.plan_kinds = {"单阶跃": "step", "稳态正弦": "sine", "线性扫频": "chirp",
                           "多阶跃": "multistep", "伪随机二值": "prbs"}
        self.plan_kind = tk.StringVar(value="单阶跃")
        self.plan_values = {key: tk.StringVar(value=value) for key, value in
                            (("duration", "12"), ("dt", "0.02"), ("amplitude", "1"), ("bias", "0"),
                             ("hold", "0.6"), ("f_start", "0.2"), ("f_end", "5"))}
        row = ttk.Frame(pane)
        row.pack(fill="x", pady=(8, 4))
        kinds = ttk.Combobox(row, textvariable=self.plan_kind, state="readonly", width=13,
                             values=list(self.plan_kinds))
        kinds.pack(side="left", padx=(0, 8))
        kinds.bind("<<ComboboxSelected>>", lambda event: self.generate_plan())
        for key, title, limits in (
            ("duration", "时长/s", SliderRange(.1, 3600, bend=1)),
            ("dt", "采样周期/s", SliderRange(1e-5, 10, bend=.001)),
            ("amplitude", "幅值", SliderRange(.001, 1000, bend=.1)),
        ):
            ttk.Label(row, text=title).pack(side="left", padx=(0, 4))
            NumericInput(row, self.plan_values[key], limits).pack(side="left", padx=(0, 8))
        ttk.Button(row, text="更新规划", command=self.generate_plan).pack(side="right")
        row = ttk.Frame(pane)
        row.pack(fill="x", pady=(0, 6))
        self.plan_fields = {}
        for key, title, limits in (
            ("bias", "偏置", SliderRange(-1000, 1000, bend=.1)),
            ("hold", "保持/s", SliderRange(.001, 100, bend=.1)),
            ("f_start", "扫频起点/Hz", SliderRange(.001, 100, bend=.05)),
            ("f_end", "终点/Hz", SliderRange(.001, 100, bend=.05)),
        ):
            field = ttk.Frame(row)
            label = ttk.Label(field, text=title)
            label.pack(side="left", padx=(0, 4))
            NumericInput(field, self.plan_values[key], limits, width=7).pack(side="left")
            self.plan_fields[key] = field, label
        ttk.Button(row, text="导出输入 CSV", command=self.export_plan).pack(side="right")
        self.plan_info = tk.StringVar()
        self.plan_info_label = ttk.Label(pane, textvariable=self.plan_info, wraplength=970, foreground=self.colors["muted"])
        self.plan_info_label.pack(fill="x", pady=(0, 6))
        self.plan_plot = plot_class(pane, "拟施加输入 u", "设备输入单位", height=220)
        self.plan_plot.pack(fill="both", expand=True)
        self.generate_plan()

    def generate_plan(self):
        try:
            kind = self.plan_kinds[self.plan_kind.get()]
            visible = {"step": ("hold",), "sine": ("f_start",), "chirp": ("f_start", "f_end"),
                       "multistep": ("hold",), "prbs": ("hold",)}[kind]
            for key, (field, label) in self.plan_fields.items():
                if key == "hold":
                    label.configure(text="阶跃时刻/s" if kind == "step" else "保持/s")
                if key == "f_start":
                    label.configure(text="正弦频率/Hz" if kind == "sine" else "扫频起点/Hz")
                if key == "bias" or key in visible:
                    field.pack(side="left", padx=(0, 8))
                else:
                    field.pack_forget()
            params = {key: float(self.plan_values[key].get())
                      for key in ("duration", "dt", "amplitude", "bias", *visible)}
            candidate = excitation_plan(kind=kind, **params)
            self.plan_result = candidate
            self.plan_plot.set_data([("输入规划", self.colors["green"], candidate["t"], candidate["u"], False)])
            self.plan_info.set(f"{len(candidate['t']):,} 点 · {1/candidate['dt']:.5g} Hz · 输入范围 {min(candidate['u']):.5g}～{max(candidate['u']):.5g}。"
                               +candidate["description"]+"\n"+candidate["note"])
            return True
        except (ValueError, TypeError, OverflowError, KeyError) as exc:
            self.plan_info.set("规划未更新："+str(exc)+" 下图如有曲线仍是上次已应用规划。")
            return False

    def export_plan(self):
        if not self.generate_plan():
            return False
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".csv", initialfile="excitation_u.csv",
                                            filetypes=[("输入规划 CSV", "*.csv")])
        if not path:
            return False
        try:
            with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                writer.writerow(("t", "u"))
                writer.writerows(zip(self.plan_result["t"], self.plan_result["u"]))
            self.status.set("已导出拟施加输入 t/u；在设备端执行后另采真实 y，不会自动发送串口命令。")
            return True
        except OSError as exc:
            self.status.set("输入规划导出失败："+str(exc))
            return False

    def build_validation(self, plot_class):
        pane = ttk.Frame(self.notebook)
        self.notebook.add(pane, text="独立记录复验")
        bar = ttk.Frame(pane)
        bar.pack(fill="x", pady=6)
        ttk.Button(bar, text="导入另一份 CSV", command=self.load_validation_file).pack(side="left")
        self.validation_open_loop = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="独立开环/外部激励", variable=self.validation_open_loop,
                        command=self.clear_validation).pack(side="left", padx=8)
        self.validation_rate = tk.StringVar(value="0")
        ttk.Label(bar, text="非一阶初始变化率").pack(side="left")
        NumericInput(bar, self.validation_rate, SliderRange(-10000, 10000, bend=.1), width=7).pack(side="left", padx=5)
        self.validation_button = ttk.Button(bar, text="仅验证当前模型", command=lambda: self.validate_record(background=True), style="Accent.TButton")
        self.validation_button.pack(side="right")
        mapping = ttk.Frame(pane)
        mapping.pack(fill="x", pady=(0, 6))
        self.validation_columns = {}
        self.validation_boxes = []
        for key, title in (("t", "时间列"), ("u", "实际输入列 u"), ("y", "输出列 y")):
            ttk.Label(mapping, text=title).pack(side="left", padx=(0, 4))
            value = self.validation_columns[key] = tk.StringVar(value="")
            box = ttk.Combobox(mapping, textvariable=value, state="readonly", width=13)
            box.pack(side="left", padx=(0, 8))
            box.bind("<<ComboboxSelected>>", lambda event: self.clear_validation())
            self.validation_boxes.append(box)
        self.validation_ms = tk.BooleanVar(value=False)
        ttk.Checkbutton(mapping, text="时间为毫秒", variable=self.validation_ms,
                        command=self.clear_validation).pack(side="left")
        self.validation_info = tk.StringVar(value="先完成辨识，再加载另一份真实 t/u/y 记录。此页固定模型参数，不会重新拟合。")
        self.validation_info_label = ttk.Label(pane, textvariable=self.validation_info, wraplength=970, foreground=self.colors["muted"])
        self.validation_info_label.pack(fill="x", pady=(0, 5))
        tabs = self.validation_tabs = CachedNotebook(pane)
        tabs.pack(fill="both", expand=True)
        replay, correlations = ttk.Frame(tabs), ttk.Frame(tabs)
        tabs.add(replay, text="独立回放与剩余误差")
        tabs.add(correlations, text="相关诊断线索")
        self.validation_output = plot_class(replay, "独立记录 y 与固定模型回放", "输出单位", include_zero=False, height=180)
        self.validation_output.pack(fill="both", expand=True, pady=(0, 5))
        self.validation_residual = plot_class(replay, "独立记录 − 模型回放（首点不计分）", "输出单位", include_zero=False, height=120)
        self.validation_residual.pack(fill="both", expand=True)
        self.validation_acf = plot_class(correlations, "自由回放残差自相关（不是创新白噪声检验）", "相关系数", x_name="lag", x_unit="点", height=150)
        self.validation_acf.pack(fill="both", expand=True, pady=(0, 5))
        self.validation_cross = plot_class(correlations, "残差与过去输入的相关（闭环仅作线索）", "相关系数", x_name="lag", x_unit="点", height=150)
        self.validation_cross.pack(fill="both", expand=True)
        self.watch_variable(self.validation_rate, lambda *_: self.clear_validation())

    def clear_validation(self):
        self._validation_generation += 1
        self.validation_result = None
        if not hasattr(self, "validation_info"):
            return
        self.validation_info.set("等待固定模型与另一份记录复验；修改模型、列映射或初态后须重新验证。")
        for plot in (self.validation_output, self.validation_residual, self.validation_acf, self.validation_cross):
            if plot.series:
                plot.set_data([])

    def load_validation_file(self, path=None):
        if path is None:
            path = filedialog.askopenfilename(parent=self, filetypes=[("独立记录 CSV", "*.csv"), ("所有文件", "*.*")])
        if not path:
            return False
        self.clear_validation()
        try:
            headers, rows = read_csv(path)
            if len(rows) < 30:
                raise ValueError("独立复验至少需要 30 点。")
            self._validation_rows, self._validation_path = rows, str(path)
            for box in self.validation_boxes:
                box.configure(values=headers)
            for key, candidates in (("t", ("t", "time_s", "t_ms", "time")), ("u", ("u", "control", "input")),
                                     ("y", ("y", "signal", "output", "measured_y"))):
                self.validation_columns[key].set(next((name for name in candidates if name in headers), ""))
            self.validation_ms.set(self.validation_columns["t"].get() == "t_ms")
            self.validation_info.set(f"已读取 {Path(path).name} · {len(rows):,} 点；确认时间/实际输入/测量列，再点“仅验证当前模型”。")
            return True
        except (OSError, ValueError, UnicodeError) as exc:
            self._validation_rows = self._validation_path = None
            self.validation_info.set("独立记录未载入："+str(exc))
            return False

    def validate_record(self, record=None, background=False):
        if self._validation_thread is not None:
            self.status.set("独立复验正在后台回放；请等待本次计算结束。")
            return False
        self.clear_validation()
        if self.result is None:
            self.validation_info.set("请先运行辨识，再固定该模型进行独立复验。")
            return False
        try:
            if record is None:
                if not self._validation_rows:
                    raise ValueError("请导入另一份包含实际 u/y 的 CSV。")
                columns = {key: value.get() for key, value in self.validation_columns.items()}
                if any(not name for name in columns.values()):
                    raise ValueError("请映射时间、实际输入 u 和测量 y 三列。")
                if len(set(columns.values())) != 3:
                    raise ValueError("t、u、y 必须映射到不同列，目标 r 或另一传感器轴不能冒充输入。")
                record = {key: [float(row[column]) for row in self._validation_rows] for key, column in columns.items()}
                if self.validation_ms.get():
                    record["t"] = [value/1000 for value in record["t"]]
            arguments = (copy.deepcopy(self.result), list(record["t"]), list(record["u"]), list(record["y"]))
            options = {"initial_rate": float(self.validation_rate.get()), "open_loop": self.validation_open_loop.get(),
                       "training_record": copy.deepcopy(self.fit_data)}
            name = Path(self._validation_path).name if self._validation_path else "独立记录"
            if background:
                generation = self._validation_generation
                self.validation_button.configure(state="disabled")
                self.validation_info.set("正在后台用固定模型回放独立记录；修改模型或映射将丢弃迟到结果。")
                results = self._validation_results

                def work():
                    try:
                        candidate, error = validate_independent(*arguments, **options), None
                    except Exception as exc:
                        candidate, error = None, str(exc)
                    results.put((generation, candidate, error, name))
                self._validation_thread = threading.Thread(target=work, daemon=True)
                self._validation_thread.start()
            else:
                self.accept_validation(validate_independent(*arguments, **options), name)
            return True
        except (ValueError, TypeError, KeyError, OverflowError, IndexError) as exc:
            self.validation_info.set("独立复验未完成："+str(exc))
            return False

    def accept_validation(self, result, name):
        self.validation_result = result
        r2 = "平台段无有效 R²" if result["r2"] is None else f"R² {result['r2']:.4g}"
        segments = " / ".join(f"{part['rmse']:.4g}" for part in result["segments"])
        self.validation_info.set(f"{name} · 固定参数自由回放 RMSE {result['rmse']:.5g} · {r2} · 前/中/后段 RMSE {segments}\n"
            +"初始输出只取独立记录首点（不计分），初始变化率由设置给定；未再拟合模型。"
            +(" 开环相关图仅作诊断，自由回放残差不是一步预测创新。" if result["open_loop"] else " 反馈数据的输入可与噪声相关，相关图不作独立性判定。"))
        if not result["correlation_resolvable"]:
            self.validation_info.set(self.validation_info.get()+" 剩余近浮点舍入精度，相关系数不解释。")
        t = result["t"]
        self.validation_output.set_data([("独立实测", self.colors["orange"], t, result["actual"], True),
                                         ("固定模型", self.colors["blue"], t, result["predicted"], False)])
        self.validation_residual.set_data([("剩余误差", self.colors["orange"], t, result["residual"], False)])
        lag, limit = result["lags"], result["correlation_reference"]
        bounds = [("约95%参考上界", self.colors["raw"], lag, [limit]*len(lag), True),
                  ("约95%参考下界", self.colors["raw"], lag, [-limit]*len(lag), True)]
        self.validation_acf.set_data([("残差自相关", self.colors["blue"], lag, result["autocorrelation"], False)]+bounds)
        self.validation_cross.set_data([("残差/过去输入", self.colors["purple"], lag, result["input_correlation"], False)]+bounds)
        self.status.set("独立记录复验完成；模型参数和控制设置保持原值。")

    def cancel(self):
        self.invalidate()
        self.cancel_button.configure(state="disabled")
        self.application_note.set("已请求取消辨识；控制参数未修改。")
        self.note.set("已取消本次模型计算。重新运行后才可应用；不会采用迟到的计算结果。")
        self.status.set("已取消模型辨识。")

    def load_step_demo(self, method):
        self.set_data(step_demo(method))
        self.method.set(self.METHODS[method])
        self.open_loop.set(True)
        self.change_method()
        return self.fit(background=True)

    def load_sweep_demo(self):
        self.set_data(sweep_demo())
        self.open_loop.set(True)
        self.frequency_panel.select_sweep()
        self.notebook.select(self.frequency_pane)
        self.frequency_panel.calculate()

    def load_demo(self):
        t = [i * 0.02 for i in range(601)]
        u = [0.0 if i < 60 else (1.0 if i < 260 else (0.4 if i < 430 else 1.2)) for i in range(len(t))]
        y, a = [0.35], math.exp(-0.02 / 0.32)
        for i in range(len(t) - 1):
            delayed = u[i - 2] if i >= 2 else 0
            y.append(a * y[-1] + 1.4 * (1 - a) * delayed + 0.35 * (1 - a))
        self.set_data({"t": t, "signal": y, "raw_signal": y, "truth": None, "u": u, "r": None,
                       "name": "开环示例：增益 1.4 / 时间常数 0.32 s / 时延 0.04 s / 偏置 0.35"})
        self.open_loop.set(True)

    def export(self):
        if not self.result:
            self.status.set("请先运行辨识，再导出结果。")
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", initialfile="identified_model.json", filetypes=[("辨识结果", "*.json")])
        if not path:
            return
        try:
            Path(path).write_text(json.dumps(asdict(self.result), ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            csv_path = Path(path).with_suffix(".csv")
            with csv_path.open("w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                columns = ("time_s", "u", "y", "model_y")
                series = (self.fit_data["t"], self.fit_data["u"], self.fit_data["y"], self.result.fit_y)
                if self.result.one_step_y:
                    columns += ("one_step_y",)
                    series += (self.result.one_step_y,)
                writer.writerow(columns)
                writer.writerows(zip(*series))
            self.status.set("已导出辨识结果 JSON 和模型回放 CSV。")
        except (ValueError, OSError) as exc:
            self.status.set("导出失败：" + str(exc))

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        for variable, trace in self._variable_traces:
            variable.trace_remove("write", trace)
        self._variable_traces.clear()
        self.frequency_panel.shutdown()
        self._validation_generation += 1
        self._generation += 1
        if self._fit_cancel is not None:
            self._fit_cancel.set()
        self.after_cancel(self._poll_id)
