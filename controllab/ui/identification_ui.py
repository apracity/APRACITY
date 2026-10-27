from __future__ import annotations

import csv
import json
import math
import queue
import threading
import tkinter as tk
from dataclasses import asdict
from pathlib import Path
from tkinter import filedialog, ttk
from controllab.ui.cached_notebook import CachedNotebook

from controllab.core.control_core import CONTROLLERS, MODELS, SimulationCancelled
from controllab.core.model_identification import identify_model


class IdentificationPanel(ttk.Frame):
    METHODS = {"auto": "自动比较：四类对象模型", "arx": "ARX：一阶离散模型", "step": "阶跃法：K / τ / L"}

    def __init__(self, parent, plot_class, colors, font, status, on_apply, on_import, on_tuning=None):
        super().__init__(parent)
        self.colors, self.status, self.on_apply = colors, status, on_apply
        self.dataset = self.result = self.fit_data = None
        self._generation, self._closed = 0, False
        self._fit_thread = None
        self._fit_cancel = None
        self._results = queue.Queue()
        self.method = tk.StringVar(value=self.METHODS["auto"])
        self.max_delay = tk.StringVar(value="10")
        self.start, self.end = tk.StringVar(), tk.StringVar()
        self.processed = tk.BooleanVar(value=False)
        self.open_loop = tk.BooleanVar(value=False)
        self.name = tk.StringVar(value="从第 1 步送入数据；辨识必须含实际输入 u。")
        self.note = tk.StringVar(value="先检查输入是否有足够变化，再拟合模型。目标 r 不能替代实际输入 u。")
        self.scores = tk.StringVar(value="训练误差 —     验证误差 —     模型参数 —")
        self.recommendation = tk.StringVar(value="自动比较一阶、二阶、积分惯性与双积分对象，再给出可用控制器。")
        self.application_note = tk.StringVar(value="先导入实际输入 u 与测量 y，再运行辨识。")
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 10))
        ttk.Button(bar, text="返回数据处理", command=on_import).pack(side="left")
        ttk.Button(bar, text="载入开环辨识示例", command=self.load_demo).pack(side="left", padx=8)
        self.transfer_button = ttk.Button(bar, text="应用到控制调试", command=self.transfer, style="Accent.TButton", state="disabled")
        self.transfer_button.pack(side="right")
        self.auto_button = ttk.Button(bar, text="推荐 PI / PID 参数", command=on_tuning or (lambda: None), state="disabled")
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
        box.bind("<<ComboboxSelected>>", self.invalidate)
        ttk.Label(row, text="最大延迟 / 点", style="Card.TLabel").pack(side="left", padx=(14, 5))
        ttk.Entry(row, textvariable=self.max_delay, width=5).pack(side="left")
        self.cancel_button = ttk.Button(row, text="取消", command=self.cancel, width=5, state="disabled")
        self.cancel_button.pack(side="right", padx=(8, 0))
        self.fit_button = ttk.Button(row, text="运行辨识", style="Accent.TButton", command=lambda: self.fit(background=True))
        self.fit_button.pack(side="right")
        options = ttk.Frame(controls, style="Card.TFrame")
        options.pack(fill="x", pady=(10, 0))
        for title, var in (("起点 / s", self.start), ("终点 / s", self.end)):
            ttk.Label(options, text=title, style="Card.TLabel").pack(side="left", padx=(0, 4))
            ttk.Entry(options, textvariable=var, width=8).pack(side="left", padx=(0, 10))
        ttk.Checkbutton(options, text="使用处理后的 y", variable=self.processed, command=self.invalidate).pack(side="left")
        ttk.Checkbutton(options, text="开环 / 外部激励记录", variable=self.open_loop, command=self.invalidate).pack(side="left", padx=10)
        ttk.Label(self, textvariable=self.scores, font=("Consolas", 11), foreground=colors["ink"]).pack(fill="x", pady=(0, 10))
        ttk.Label(self, textvariable=self.recommendation, foreground=colors["ink"], font=(font, 10, "bold")).pack(fill="x", pady=(0, 5))
        self.note_label = ttk.Label(self, textvariable=self.application_note, wraplength=1030,
                                   foreground=colors["muted"], justify="left")
        self.note_label.pack(fill="x", pady=(0, 8))
        self.notebook = CachedNotebook(self)
        self.notebook.pack(fill="both", expand=True)
        plots, comparison = ttk.Frame(self.notebook), ttk.Frame(self.notebook)
        self.notebook.add(plots, text="实测输出、模型回放与输入")
        self.notebook.add(comparison, text="候选比较与应用依据")
        plots.columnconfigure(0, weight=1)
        plots.rowconfigure(0, weight=3, minsize=120)
        plots.rowconfigure(1, weight=2, minsize=105)
        self.output_plot = plot_class(plots, "实测输出与模型回放", "设备定义单位", include_zero=False,
                                      selection_callback=self.select_range, height=300)
        self.output_plot.grid(row=0, column=0, sticky="nsew", pady=(0, 10))
        self.input_plot = plot_class(plots, "实际输入 u", "设备定义单位", height=170)
        self.input_plot.grid(row=1, column=0, sticky="nsew")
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
        self._candidates = []
        self.note.trace_add("write", lambda *_: self.show_candidate())
        self.bind("<Configure>", lambda event: self.note_label.configure(wraplength=max(400, event.width-10)))
        for var in (self.max_delay, self.start, self.end):
            var.trace_add("write", lambda *_: self.invalidate())
        self._poll_id = self.after(80, self.poll)

    def invalidate(self, *_):
        self._generation += 1
        if self._fit_cancel is not None:
            self._fit_cancel.set()
        self.result = self.fit_data = None
        self.transfer_button.configure(state="disabled")
        self.auto_button.configure(state="disabled")
        self.scores.set("参数或区间已修改，请重新辨识。")
        self.recommendation.set("等待新的模型比较结果。")
        self.application_note.set("修改数据、算法或时间区间后，旧模型不能继续应用。")
        self._candidates = []
        self.candidate_table.delete(*self.candidate_table.get_children())
        self.note.set("参数或区间已修改，请重新辨识并核对模型回放。")
        if self.dataset:
            self.draw()

    def set_data(self, dataset):
        self.dataset = dict(dataset)
        self.processed.set(False)
        self.open_loop.set(False)
        self.start.set(str(dataset["t"][0]))
        self.end.set(str(dataset["t"][-1]))
        self.invalidate()
        has_input = dataset.get("u") is not None
        self.name.set(f"{dataset.get('name', '采样记录')}  /  {len(dataset['t']):,} 点  /  " + ("含实际输入 u" if has_input else "缺少实际输入 u，请回第 1 步映射输入列"))
        self.application_note.set("自动比较至少需要 60 点及多次变化的输入；目标 r 不能代替实际输入 u。")
        processing = dataset.get("processing")
        if isinstance(processing, dict) and processing.get("fourier_offline"):
            self.application_note.set("当前 y 是傅里叶离线重建，拟合不能代替原始记录验证；使用了未来样本，不代表设备实时滤波。去均值后请核对工作点与目标坐标。")
        self.note.set("默认比较一阶、二阶、积分惯性与双积分对象，使用原始 y。训练段拟合、留出段比较回放，选型仍需新数据复核。\n"
                      "滚轮缩放、拖拽选区；双击恢复。闭环含噪数据可能有偏。候选误差接近或激励不足时，不直接应用。")
        self.output_plot.reset_view()
        self.input_plot.reset_view()
        self.draw()

    def clear(self):
        self.dataset = self.result = self.fit_data = None
        self.invalidate()
        self.name.set("从第 1 步送入数据；辨识必须含实际输入 u。")
        self.scores.set("训练误差 —     验证误差 —     模型参数 —")
        self.note.set("请先导入数据。目标 r 不能替代实际输入 u。")
        self.application_note.set("先导入实际输入 u 与测量 y，再运行辨识。")
        self.output_plot.set_data([])
        self.input_plot.set_data([])

    def select_range(self, bounds):
        self.start.set(f"{bounds[0]:.9g}")
        self.end.set(f"{bounds[1]:.9g}")

    def selected_data(self):
        data = self.dataset
        if not data or data.get("u") is None:
            raise ValueError("辨识需要实际施加输入 u。请先在数据处理中选择输入列，或使用含 u 的串口记录。")
        start, end = float(self.start.get()), float(self.end.get())
        if not math.isfinite(start) or not math.isfinite(end) or start >= end:
            raise ValueError("请设置有限、递增的辨识时间区间。")
        indices = [i for i, t in enumerate(data["t"]) if start <= t <= end]
        if len(indices) < 30:
            raise ValueError("辨识区间至少需要 30 个采样点。")
        key = "signal" if self.processed.get() else "raw_signal"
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
            if method == "step" and not self.open_loop.get():
                raise ValueError("阶跃法需要开环输入阶跃和稳定平台。请核对记录后勾选开环实验。")
            if method == "auto" and len(record["t"]) < 60:
                raise ValueError("自动比较至少需要 60 个采样点，并包含多次输入变化。")
            delay = float(self.max_delay.get())
            if not delay.is_integer() or not 0 <= delay <= 30:
                raise ValueError("最大延迟应为 0～30 之间的整数采样点。")
        except (ValueError, TypeError, KeyError, IndexError, StopIteration) as exc:
            self.note.set(str(exc))
            self.application_note.set("未开始：" + str(exc))
            self.status.set("辨识未开始：" + str(exc))
            return False
        generation = self._generation
        cancel = self._fit_cancel = threading.Event()
        self.cancel_button.configure(state="normal")
        self.application_note.set("正在后台比较模型；完成后先看回放和候选差异，再应用到控制。")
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
            def work():
                result, error = compute()
                self._results.put((generation, record, result, error))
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
        stats = result.stats
        def number(key):
            value = stats.get(key)
            return "—" if value is None else f"{value:.4g}"
        self.scores.set(f"训练 RMSE {number('train_rmse')}    验证 RMSE {number('validation_rmse')}    "
                        + self.model_parameters(result))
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
            self.application_note.set("可应用到控制调试；先确认输入单位、执行限幅与回放效果。")
            warnings.append("转入控制的坐标与初始状态约定：" + str(stats.get("offset_semantics", "使用辨识输出偏置作为增量零点。")))
        else:
            self.recommendation.set(f"候选对象：{kind}  /  暂不自动应用")
            self.application_note.set("不能直接应用：" + "；".join(reasons or ["模型或验证条件未满足。请检查候选比较。"] ))
            warnings.extend(reasons)
        if result.model_kind != "first":
            warnings.append("一阶对象的 PI / PID 搜索不适用于当前模板。这里的 PID、串级或 PD 建议来自模板规则与闭环响应核查，可先应用到控制调试。")
        self.note.set(result.explanation + "\n" + " ".join(warnings))
        self.transfer_button.configure(state="normal" if self.can_transfer(result) else "disabled")
        self.auto_button.configure(state="normal" if self.can_transfer(result) and result.model_kind == "first"
                                   and result.stats.get("method") in ("arx", "auto") else "disabled")
        self.show_candidates(result)
        self.status.set("模型辨识完成；请检查回放曲线和验证误差。")
        self.draw()

    def draw(self):
        data = self.dataset
        if not data:
            return
        ys = data["signal"] if self.processed.get() else data.get("raw_signal", data["signal"])
        series = [("辨识用 y", self.colors["blue"], data["t"], ys, False)]
        if self.result and self.fit_data:
            series.append(("模型回放", self.colors["orange"], self.fit_data["t"], self.result.fit_y, True))
        self.output_plot.set_data(series)
        self.input_plot.set_data([("实际 u", self.colors["green"], data["t"], data["u"], False)] if data.get("u") is not None else [])

    def transfer(self):
        if self.result and self.can_transfer(self.result):
            return self.on_apply(self.result, self.fit_data, self.processed.get())
        self.status.set("当前模型不能直接应用，请查看候选比较中的原因。")
        return False

    @staticmethod
    def can_transfer(result):
        if not result.transferable or result.stats.get("ambiguous", False):
            return False
        return result.stats.get("method") != "auto" or bool(getattr(result, "recommended_config", {}))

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
        if result.stats.get("method") == "auto" and result.transferable and not getattr(result, "recommended_config", {}):
            reasons.append("尚未得到可验证的控制参数配置。")
        if not result.transferable and not reasons:
            reasons.append("模型映射、输入激励或回放误差未通过检查。")
        return list(dict.fromkeys(str(reason) for reason in reasons))

    def show_candidates(self, result):
        self._candidates = list(getattr(result, "candidates", []) or [])
        if not self._candidates:
            self._candidates = [{"model_kind": result.model_kind, "label": MODELS.get(result.model_kind, result.model_kind),
                "gain": result.gain, "tau": result.tau, "delay": result.delay,
                "train_rmse": result.stats.get("train_rmse"), "validation_rmse": result.stats.get("validation_rmse"),
                "validation_r2": result.stats.get("validation_r2"), "transferable": result.transferable,
                "rejection_reason": "；".join(self.application_reasons(result))}]
        self.candidate_table.delete(*self.candidate_table.get_children())
        def fmt(value):
            return "—" if value is None else f"{value:.4g}"
        for index, candidate in enumerate(self._candidates):
            state = ("拟合通过" if candidate.get("transferable") else
                     candidate.get("rejection_reason") or "仅供比较，需补充验证")
            if candidate.get("model_kind") == result.model_kind:
                state = "当前选择 / " + state
            self.candidate_table.insert("", "end", iid=str(index), values=(
                candidate.get("label", MODELS.get(candidate.get("model_kind"), candidate.get("model_kind", "候选"))),
                fmt(candidate.get("train_rmse")), fmt(candidate.get("validation_rmse")),
                fmt(candidate.get("validation_r2")), self.model_parameters(candidate), state))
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

    def cancel(self):
        self.invalidate()
        self.cancel_button.configure(state="disabled")
        self.application_note.set("已请求取消辨识；控制参数未修改。")
        self.note.set("已取消本次模型计算。重新运行后才可应用；不会采用迟到的计算结果。")
        self.status.set("已取消模型辨识。")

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
                writer.writerow(("time_s", "u", "y", "model_y", "one_step_y"))
                writer.writerows(zip(self.fit_data["t"], self.fit_data["u"], self.fit_data["y"], self.result.fit_y, self.result.one_step_y))
            self.status.set("已导出辨识结果 JSON 和模型回放 CSV。")
        except (ValueError, OSError) as exc:
            self.status.set("导出失败：" + str(exc))

    def shutdown(self):
        self._closed = True
        self._generation += 1
        if self._fit_cancel is not None:
            self._fit_cancel.set()
        self.after_cancel(self._poll_id)
