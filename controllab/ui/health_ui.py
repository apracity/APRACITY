"""Snapshot-based acquisition checks and evidence-led debugging actions."""
from __future__ import annotations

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
from controllab.ui.cached_notebook import CachedNotebook

from controllab.core.control_core import Config, SimulationCancelled


class HealthPanel(ttk.Frame):
    def __init__(self, parent, plot_class, colors, font, status, sources, get_config,
                 on_capture, on_control, on_frequency, diagnostics=False):
        super().__init__(parent)
        self.colors, self.status, self.sources, self.get_config = colors, status, dict(sources), get_config
        self.diagnostics = diagnostics
        self.result = self.diagnosis = self.snapshot = None
        self._worker = self._cancel = None
        self._generation, self._closed, self._messages = 0, False, queue.Queue()
        self.source = tk.StringVar(value=next(iter(self.sources)))
        self.bandwidth = tk.StringVar(value="")
        self.note = tk.StringVar(value="选择记录后体检；结果是固定快照，采集可以继续。")
        self.source_note = tk.StringVar(value="尚未计算。时间来自记录本身；串口设备时间与电脑接收时间分开看待。")
        self._analyzed_signature = None
        style = ttk.Style(self)
        style.configure("Health.TButton", padding=(8, 5), font=(font, 9))
        style.configure("Health.Accent.TButton", padding=(8, 5), font=(font, 9, "bold"))
        controls = ttk.Frame(self, style="Panel.TFrame", padding=(8, 6))
        controls.pack(fill="x", pady=(0, 6))
        row = ttk.Frame(controls, style="Card.TFrame")
        row.pack(fill="x")
        ttk.Label(row, text="检查来源", style="Card.TLabel").pack(side="left", padx=(0, 6))
        ttk.Combobox(row, textvariable=self.source, values=list(self.sources), width=19,
                     state="readonly" if len(self.sources) > 1 else "disabled").pack(side="left")
        ttk.Label(row, text="带宽 / Hz（可选）", style="Card.TLabel").pack(side="left", padx=(12, 5))
        NumericInput(row, self.bandwidth, SliderRange(.001, 1000, bend=.05), width=9).pack(side="left")
        self.start_button = ttk.Button(row, text="体检并给出诊断" if diagnostics else "体检当前记录",
                                       command=self.start, style="Health.Accent.TButton")
        self.start_button.pack(side="left", padx=(12, 6))
        ttk.Button(row, text="取消", command=self.cancel, width=5, style="Health.TButton").pack(side="left")
        ttk.Button(row, text="导出体检 JSON", command=self.export, style="Health.TButton").pack(side="right")
        self.source_label = ttk.Label(controls, textvariable=self.source_note, style="Muted.TLabel", wraplength=1000)
        self.source_label.pack(fill="x", pady=(6, 0))
        cards = ttk.Frame(self)
        cards.pack(fill="x", pady=(0, 6))
        self.values = {}
        for column, (key, title) in enumerate((("effective_fs", "有效采样率 / Hz"), ("mean_dt", "平均间隔 / s"),
                                                ("jitter_cv", "间隔变异系数 / %"), ("max_gap", "最大间隔 / s"),
                                                ("sampling_ratio", "采样率 / 带宽"))):
            cards.columnconfigure(column, weight=1, uniform="health")
            frame = ttk.Frame(cards, style="Panel.TFrame", padding=(8, 5))
            frame.grid(row=0, column=column, sticky="nsew", padx=(0, 6 if column < 4 else 0))
            label = ttk.Label(frame, text=title, style="Muted.TLabel", wraplength=150)
            label.pack(anchor="w")
            value = ttk.Label(frame, text="—", style="Card.TLabel", font=("Consolas", 15, "bold"))
            value.pack(anchor="w", pady=(2, 0))
            frame.bind("<Configure>", lambda e, caption=label: caption.configure(wraplength=max(70, e.width-20)))
            self.values[key] = value
        self.notebook = CachedNotebook(self)
        self.notebook.pack(fill="both", expand=True)
        timing, metrics = ttk.Frame(self.notebook), ttk.Frame(self.notebook)
        self.notebook.add(timing, text="时序：每次采样间隔")
        self.notebook.add(metrics, text="体检数据与判断依据")
        self.interval_plot = plot_class(timing, "原始记录的相邻时间差", "采样间隔 / s", x_name="k", x_unit="点", include_zero=False)
        self.interval_plot.pack(fill="both", expand=True)
        self.table = ttk.Treeview(metrics, columns=("name", "value", "state"), show="headings", height=8)
        for key, title, width in (("name", "检查项目", 320), ("value", "数值与单位", 260), ("state", "提示", 260)):
            self.table.heading(key, text=title)
            self.table.column(key, width=width, stretch=True)
        metric_scroll = ttk.Scrollbar(metrics, orient="vertical", command=self.table.yview)
        metric_scroll.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=metric_scroll.set)
        self.table.pack(fill="both", expand=True)
        self.detail_box = ttk.Frame(metrics)
        self.detail_box.pack(side="bottom", fill="x", pady=(6, 0), before=self.table)
        self.detail_text = tk.Text(self.detail_box, height=6, wrap="word", background=colors["card"], foreground=colors["ink"],
                                   font=(font, 9), relief="flat", padx=10, pady=8, state="disabled")
        self.detail_text.pack(side="left", fill="both", expand=True)
        detail_scroll = ttk.Scrollbar(self.detail_box, orient="vertical", command=self.detail_text.yview)
        detail_scroll.pack(side="right", fill="y")
        self.detail_text.configure(yscrollcommand=detail_scroll.set)
        if diagnostics:
            self.diagnosis_page = ttk.Frame(self.notebook)
            self.notebook.add(self.diagnosis_page, text="可能原因与下一轮实验")
            body = ttk.Panedwindow(self.diagnosis_page, orient="horizontal")
            body.pack(fill="both", expand=True)
            choices, detail = ttk.Frame(body), ttk.Frame(body)
            body.add(choices, weight=2)
            body.add(detail, weight=3)
            self.diagnosis_table = ttk.Treeview(choices, columns=("title", "severity"), show="headings", height=3)
            self.diagnosis_table.heading("title", text="根据记录提出的假设")
            self.diagnosis_table.heading("severity", text="处理顺序")
            self.diagnosis_table.column("title", width=230)
            self.diagnosis_table.column("severity", width=75)
            self.diagnosis_table.pack(fill="both", expand=True)
            self.diagnosis_table.bind("<<TreeviewSelect>>", self.show_diagnosis)
            self.diagnosis_text = tk.Text(detail, wrap="word", background=colors["card"], foreground=colors["ink"],
                                         relief="flat", padx=14, pady=10, font=(font, 10), state="disabled")
            self.diagnosis_text.pack(fill="both", expand=True, padx=(6, 0))
            scrollbar = ttk.Scrollbar(self.diagnosis_text, orient="vertical", command=self.diagnosis_text.yview)
            scrollbar.pack(side="right", fill="y")
            self.diagnosis_text.configure(yscrollcommand=scrollbar.set)
        footer = ttk.Frame(self)
        footer.pack(side="bottom", fill="x", pady=(4, 0), before=self.notebook)
        actions = ttk.Frame(footer)
        actions.pack(fill="x", pady=(2, 0))
        ttk.Button(actions, text="回采集补充记录", command=on_capture, style="Health.TButton").pack(side="left")
        ttk.Button(actions, text="核对控制参数", command=on_control, style="Health.TButton").pack(side="left", padx=8)
        ttk.Button(actions, text="查看频域体检", command=on_frequency, style="Health.TButton").pack(side="left")
        self.note_label = ttk.Label(footer, textvariable=self.note, foreground=colors["muted"], wraplength=1000, justify="left", font=(font, 9))
        self.note_label.pack(fill="x", pady=(4, 0))
        self._layout_state = (None, None)
        self.bind("<Configure>", self.resize_layout)
        for var in (self.source, self.bandwidth):
            var.trace_add("write", lambda *_: self.invalidate("条件已改变，请重新体检。"))
        self._poll_id = self.after(100, self.poll)
        self.bind("<Destroy>", lambda event: self.shutdown() if event.widget is self else None, add="+")

    def resize_layout(self, event):
        if event.widget is not self:
            return
        compact = event.height < 500
        width, was_compact = self._layout_state
        if event.width != width:
            self.note_label.configure(wraplength=max(300, event.width-10))
            self.source_label.configure(wraplength=max(300, event.width-24))
        if compact != was_compact:
            if compact and self.source_label.winfo_manager():
                self.source_label.pack_forget()
            elif not compact and not self.source_label.winfo_manager():
                self.source_label.pack(fill="x", pady=(6, 0))
            self.detail_text.configure(height=4 if compact else 6)
        self._layout_state = (event.width, compact)

    def signature(self):
        try:
            config = self.get_config()
            config = None if config is None else asdict(config)
        except (ValueError, TypeError):
            config = None
        return self.source.get(), self.bandwidth.get(), json.dumps(config, sort_keys=True)

    def invalidate(self, reason="数据已改变，请重新体检。"):
        self._generation += 1
        if self._cancel:
            self._cancel.set()
        self.result = self.diagnosis = self.snapshot = None
        self._analyzed_signature = None
        for label in self.values.values():
            label.configure(text="—")
        self.table.delete(*self.table.get_children())
        self.interval_plot.set_data([])
        self.set_text(self.detail_text, "")
        if self.diagnostics:
            self.diagnosis_table.delete(*self.diagnosis_table.get_children())
            self.set_text(self.diagnosis_text, "")
        self.note.set(reason)

    def start(self):
        if self._worker is not None:
            self.note.set("上一次体检正在结束，请稍候。")
            return False
        try:
            source = self.sources[self.source.get()]()
            if not source:
                raise ValueError("当前没有记录。请先采集，或在数据处理页导入记录。")
            source = copy.deepcopy(source)
            if "t" not in source or "y" not in source:
                raise ValueError("体检需要时间 t 和原始输出 y。")
            try:
                config = self.get_config()
                config = None if config is None else Config.from_dict(asdict(config))
            except (ValueError, TypeError):
                if self.diagnostics:
                    raise ValueError("诊断前需登记有效的实机参数；采集页仍可单独检查时序。") from None
                config = None
            bandwidth = float(self.bandwidth.get()) if self.bandwidth.get().strip() else source.get("bandwidth_hz")
            if bandwidth is not None and (isinstance(bandwidth, bool) or not math.isfinite(bandwidth) or bandwidth <= 0):
                raise ValueError("带宽应为大于零的有限数值，单位 Hz；不确定时留空。")
        except (ValueError, TypeError, KeyError) as exc:
            self.note.set("未开始：" + str(exc))
            return False
        self.invalidate("正在检查原始时序与记录证据…")
        generation, signature = self._generation, self.signature()
        token = self._cancel = threading.Event()
        self.start_button.configure(state="disabled")
        def work():
            try:
                from controllab.core.acquisition_health import analyze_acquisition
                health = analyze_acquisition(source["t"], source["y"], u=source.get("u"), r=source.get("r"),
                    seq=source.get("seq"), declared_dt=None if config is None else config.dt, bandwidth_hz=bandwidth,
                    transport_stats=source.get("transport_stats"), cancel_event=token)
                diagnosis = None
                if self.diagnostics:
                    if config is None or source.get("u") is None or source.get("r") is None:
                        raise ValueError("诊断还需要本轮实机参数、实际输入 u 和目标 r。时序结果可在采集页单独检查。")
                    from controllab.core.diagnosis import diagnose_recording
                    diagnosis = diagnose_recording(source["t"], source["r"], source["y"], source["u"], config,
                        timing=health, frequency=source.get("frequency"), cancel_event=token)
                self._messages.put((generation, signature, "done", (health, diagnosis, source, config, bandwidth)))
            except SimulationCancelled:
                self._messages.put((generation, signature, "cancelled", None))
            except Exception as exc:
                self._messages.put((generation, signature, "error", str(exc)))
        self._worker = threading.Thread(target=work, daemon=True, name="acquisition-health")
        self._worker.start()
        return True

    def poll(self):
        if self._closed:
            return
        if self._analyzed_signature is not None and self.signature() != self._analyzed_signature:
            self.invalidate("对照参数已改变，请重新体检。")
        if self._worker is not None and not self._worker.is_alive():
            self._worker = None
            self.start_button.configure(state="normal")
        while True:
            try:
                generation, signature, kind, result = self._messages.get_nowait()
            except queue.Empty:
                break
            if generation != self._generation:
                continue
            if signature != self.signature():
                self.invalidate("对照参数已改变，请重新体检。")
                continue
            if kind == "done":
                self.result, self.diagnosis, source, config, bandwidth = result
                self.snapshot = {"record": source, "config": None if config is None else asdict(config), "bandwidth_hz": bandwidth}
                self._analyzed_signature = signature
                self.render()
            elif kind == "error":
                self.note.set("体检未完成：" + result)
            else:
                self.note.set("体检已取消。")
        self._poll_id = self.after(100, self.poll)

    @staticmethod
    def number(value):
        if value is None:
            return "—"
        if isinstance(value, bool):
            return "是" if value else "否"
        return f"{value:.5g}" if isinstance(value, (float, int)) else str(value)

    @staticmethod
    def set_text(widget, text):
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def render(self):
        stats = self.result.stats
        for key, label in self.values.items():
            value = stats.get(key)
            if key == "sampling_ratio":
                value = stats.get("samples_per_bandwidth")
            if key == "jitter_cv" and value is not None:
                value *= 100
            text = "<0.001" if key == "jitter_cv" and value is not None and 0 < value < .001 else self.number(value)
            label.configure(text=text, foreground=self.colors["ink"])
            if key == "sampling_ratio" and value is not None and value <= 5+1e-10:
                text += " · 先修正"
                label.configure(foreground="#9c302b")
            elif key == "sampling_ratio" and value is not None and value < 10:
                text += " · 留意"
                label.configure(foreground=self.colors["orange"])
            label.configure(text=text)
        states = {"ok": "正常", "info": "提示", "warning": "需关注", "error": "先修复", "unknown": "尚无依据"}
        self.table.delete(*self.table.get_children())
        for row in self.result.rows:
            value = self.number(row.get("value"))
            unit = row.get("unit", "")
            self.table.insert("", "end", values=(row.get("label", row.get("code", "")), value+(" "+unit if unit else ""),
                                                  states.get(row.get("severity"), row.get("severity", "提示"))))
        source = self.snapshot["record"]
        config = self.snapshot["config"]
        self.source_note.set(f"快照：{source.get('name', self.source.get())} / {len(source['t']):,} 点 / " +
                             (f"对照 Ts={config['dt']:g} s" if config else "未指定对照采样周期") +
                             (f" / 带宽 {self.snapshot['bandwidth_hz']:g} Hz" if self.snapshot["bandwidth_hz"] else " / 未提供带宽，暂不判断采样倍数"))
        self.set_text(self.detail_text, self.source_note.get()+"\n\n"+self.result.explanation+"\n\n"+"\n".join(self.result.warnings))
        t = source["t"]
        gaps = [b-a for a, b in zip(t, t[1:])]
        indices = list(range(1, len(t)))
        series = [("实际间隔", self.colors["blue"], indices, gaps, False)]
        if config:
            series.append(("参数 Ts", self.colors["orange"], indices, [config["dt"]]*len(gaps), True))
        self.interval_plot.set_data(series)
        if self.diagnosis is not None:
            self.diagnosis_table.delete(*self.diagnosis_table.get_children())
            for index, item in enumerate(self.diagnosis.items):
                self.diagnosis_table.insert("", "end", iid=str(index), values=(item.title, states.get(item.severity, item.severity)))
            if self.diagnosis.items:
                self.diagnosis_table.selection_set("0")
                self.show_diagnosis()
                self.notebook.select(self.diagnosis_page)
            else:
                self.set_text(self.diagnosis_text, "当前规则没有足够证据提出具体原因。请先完成实测与模型比较，再采集另一组任务记录复核。")
        self.note.set("固定快照。诊断只提出待验证假设；完整依据与边界见“体检数据与判断依据”。")
        self.status.set("采样与记录体检完成。")

    def show_diagnosis(self, event=None):
        if self.diagnosis is None or not self.diagnosis_table.selection():
            return
        item = self.diagnosis.items[int(self.diagnosis_table.selection()[0])]
        sections = [item.title, "已观察到的证据\n"+"\n".join("• "+line for line in item.evidence),
                    "怎样验证\n"+"\n".join("• "+line for line in item.verify),
                    "下一轮实验\n"+"\n".join("• "+line for line in item.next_experiment)]
        self.set_text(self.diagnosis_text, "\n\n".join(sections)+"\n\n"+self.diagnosis.explanation)

    def cancel(self):
        self.invalidate("体检已取消。")

    def export(self):
        if self.result is None or self._analyzed_signature != self.signature():
            self.note.set("请先按当前设置重新体检，再导出。")
            return False
        path = filedialog.asksaveasfilename(parent=self, initialfile="debugging_health.json", defaultextension=".json", filetypes=[("体检结果", "*.json")])
        if not path:
            return False
        try:
            payload = {"snapshot": self.snapshot, "health": asdict(self.result),
                       "diagnosis": None if self.diagnosis is None else asdict(self.diagnosis)}
            Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            self.note.set("已导出体检依据与固定快照："+path)
            return True
        except (ValueError, TypeError, OSError) as exc:
            self.note.set("导出未完成："+str(exc))
            return False

    def report_payload(self):
        """Return the analysed fixed snapshot; never re-run or touch hardware."""
        if self.result is None or self._analyzed_signature != self.signature():
            return None
        return {"source": self.source.get(), "bandwidth": self.bandwidth.get(),
                "health": asdict(self.result),
                "diagnosis": None if self.diagnosis is None else asdict(self.diagnosis),
                "snapshot": copy.deepcopy(self.snapshot)}

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        if self._cancel:
            self._cancel.set()
        self.after_cancel(self._poll_id)
