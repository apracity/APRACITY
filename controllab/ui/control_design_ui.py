"""Independent classical compensator design and finite model variation checks."""
from dataclasses import asdict
import json
import queue
import threading
import tkinter as tk
from tkinter import ttk, filedialog

from controllab.ui.parameter_slider import NumericInput, SliderRange
from pathlib import Path
import numpy as np
from controllab.core.classical_design import design_compensator, uncertainty_scan, recommend_under_variation
from controllab.ui.cached_notebook import CachedNotebook
from controllab.ui.frequency_plot import FrequencyPlot


class ControlDesignPanel(ttk.Frame):
    def __init__(self, parent, plot_class, colors, font, get_config, on_adopt=None):
        super().__init__(parent)
        self.colors, self.get_config = colors, get_config
        self.on_adopt, self.recommendation = on_adopt, None
        self.scheduler = self.winfo_toplevel()
        self.queue = queue.Queue()
        self.cancel_event = threading.Event()
        self.closed, self.busy = False, False
        self.result = self.scan = None
        self.note = tk.StringVar(value="读取当前对象模型；补偿设计为独立的 P+补偿实验，原有控制参数不变。")
        ttk.Label(self, textvariable=self.note, wraplength=900, justify="left").pack(fill="x", pady=5)
        self.tabs = CachedNotebook(self)
        self.tabs.pack(fill="both", expand=True)
        design, robust = ttk.Frame(self.tabs), ttk.Frame(self.tabs)
        self.tabs.add(design, text="根轨迹与超前/滞后")
        self.tabs.add(robust, text="模型变化复验")
        self.mode = tk.StringVar(value="lead")
        self.parameters = {k: tk.StringVar(value=v) for k, v in dict(gain="1", zero_hz="1", pole_hz="5", maximum_gain="20").items()}
        row = ttk.Frame(design)
        row.pack(fill="x", pady=5)
        ttk.Combobox(row, textvariable=self.mode, values=("p", "lead", "lag"), state="readonly", width=7).pack(side="left")
        for key, title in (("gain", "K"), ("zero_hz", "原型零点 Hz"), ("pole_hz", "原型极点 Hz"), ("maximum_gain", "轨迹最大K")):
            ttk.Label(row, text=title).pack(side="left", padx=(7, 2))
            minimum = 0 if key == "gain" else .001
            NumericInput(row, self.parameters[key], SliderRange(minimum, 1000, bend=.1), width=6).pack(side="left")
        actions = ttk.Frame(design)
        actions.pack(fill="x", pady=4)
        ttk.Button(actions, text="读取当前模型并计算", command=self.start_design).pack(side="left")
        ttk.Button(actions, text="导出数字补偿系数", command=self.export_design).pack(side="left", padx=5)
        ttk.Label(actions, text="lead=超前（极点>零点）；lag=滞后（极点<零点）；p=比例").pack(side="left", padx=4)
        figures = CachedNotebook(design)
        figures.pack(fill="both", expand=True)
        self.design_plots = {}
        for key, title in (("step", "单位阶跃"), ("poles", "z平面根轨迹"), ("magnitude", "开环幅频"), ("phase", "开环相频")):
            pane = ttk.Frame(figures)
            figures.add(pane, text=title)
            if key == "step":
                plot = plot_class(pane, "单位阶跃（独立线性补偿回路，不限幅）", "输出")
            else:
                plot = FrequencyPlot(pane, title, "dB" if key == "magnitude" else "°" if key == "phase" else "", poles=key == "poles", colors=colors)
            plot.pack(fill="both", expand=True)
            self.design_plots[key] = plot
        self.spread, self.delay_extra = tk.StringVar(value="20"), tk.StringVar(value="0.02")
        row = ttk.Frame(robust)
        row.pack(fill="x", pady=5)
        for title, var, limits in (("K与动态参数 ±%", self.spread, SliderRange(0, 80, 1)),
                                   ("时延附加 ±s", self.delay_extra, SliderRange(0, 1, .001))):
            ttk.Label(row, text=title).pack(side="left", padx=5)
            NumericInput(row, var, limits).pack(side="left")
        ttk.Button(row, text="按当前控制器复验", command=self.start_scan).pack(side="left", padx=5)
        ttk.Button(row, text="取消", command=self.cancel_event.set).pack(side="left")
        recommendations = ttk.Frame(robust)
        recommendations.pack(fill="x", pady=3)
        ttk.Button(recommendations, text="按最差工况比较 PID 候选", command=lambda: self.start("recommend")).pack(side="left")
        self.adopt_button = ttk.Button(recommendations, text="采用建议并重新仿真", command=self.adopt, state="disabled")
        self.adopt_button.pack(side="left", padx=5)
        self.scan_plot = plot_class(robust, "模型参数角点的有限时长响应", "输出")
        self.scan_plot.pack(fill="both", expand=True)
        table_frame = ttk.Frame(robust)
        table_frame.pack(fill="x", pady=5)
        self.table = ttk.Treeview(table_frame, columns=("case", "overshoot", "settling", "saturation"), show="headings", height=6)
        for key, title in (("case", "参数工况"), ("overshoot", "超调 %"), ("settling", "调节时间 s"), ("saturation", "限幅占比 %")):
            self.table.heading(key, text=title)
            self.table.column(key, width=150, stretch=True)
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=self.table.yview)
        scrollbar.pack(side="right", fill="y")
        self.table.configure(yscrollcommand=scrollbar.set)
        self.table.pack(side="left", fill="x", expand=True)
        self._poll = self.scheduler.after(100, self.poll)
        self.bind("<Destroy>", lambda event: self.shutdown() if event.widget is self else None, add="+")

    def invalidate(self):
        self.cancel_event.set()
        self.result = self.scan = self.recommendation = None
        self.adopt_button.configure(state="disabled")
        self.table.delete(*self.table.get_children())
        for plot in (*self.design_plots.values(), self.scan_plot):
            plot.set_data([])
        self.note.set("已切换实验，请读取当前对象重新计算。")

    def start(self, kind):
        if self.busy:
            self.note.set("已有计算在运行，可取消后重新计算。")
            return False
        try:
            config = self.get_config()
            values = {k: float(v.get()) for k, v in self.parameters.items()}
            mode, spread, extra = self.mode.get(), float(self.spread.get()), float(self.delay_extra.get())
            if kind == "scan" and config.duration/config.dt > 50000:
                raise ValueError("模型变化复验每条限 50000 点，请缩短时长或调整采样周期。")
        except (ValueError, TypeError) as exc:
            self.note.set("未启动："+str(exc))
            return False
        self.cancel_event.clear()
        self.busy = True
        signature = asdict(config)
        self.note.set("正在计算；页面仍可切换，结果绑定本次参数快照。")
        def work():
            try:
                if kind == "design":
                    result = design_compensator(config, mode=mode, **values)
                elif kind == "recommend":
                    result = recommend_under_variation(config, spread, extra, self.cancel_event)
                else:
                    result = uncertainty_scan(config, spread, extra, self.cancel_event)
                self.queue.put((kind, result, signature, None))
            except Exception as exc:
                self.queue.put((kind, None, signature, str(exc) or "已取消"))
        threading.Thread(target=work, daemon=True, name="control-design").start()
        return True

    def start_design(self):
        return self.start("design")

    def start_scan(self):
        return self.start("scan")

    def poll(self):
        if self.closed:
            return
        try:
            kind, result, signature, error = self.queue.get_nowait()
        except queue.Empty:
            pass
        else:
            self.busy = False
            if self.cancel_event.is_set():
                self.note.set("已取消，未应用此次计算。")
            elif error:
                self.note.set("未完成："+error)
            else:
                try:
                    stale = signature != asdict(self.get_config())
                except ValueError:
                    stale = True
                if kind == "design":
                    self.display_design(result)
                elif kind == "recommend":
                    self.recommendation = result
                    self.display_scan(result["best"]["scan"])
                    best = result["best"]
                    self.note.set(f"局部推荐 {best['label']}：Kp={best['config'].kp:.5g}、Ki={best['config'].ki:.5g}，最差角点评分 {best['worst_score']:.6g}。"+result["note"])
                    self.adopt_button.configure(state="normal" if not stale and self.on_adopt else "disabled")
                else:
                    self.display_scan(result)
                if stale:
                    self.note.set("当前参数已变化，下图是上次快照。"+self.note.get())
        self._poll = self.scheduler.after(100, self.poll)

    def adopt(self):
        if self.recommendation is None or self.on_adopt is None:
            return False
        try:
            if asdict(self.get_config()) != self.recommendation["source"]:
                raise ValueError("控制参数已变化，请重新比较候选。")
            self.on_adopt(self.recommendation["best"]["config"])
            self.adopt_button.configure(state="disabled")
            return True
        except ValueError as exc:
            self.note.set("未采用："+str(exc))
            return False

    def display_design(self, result):
        self.result = result
        c = self.colors
        self.design_plots["step"].set_data([("输出", c["blue"], result["t"], result["output"], False)])
        roots = result["branches"]
        lines = [(f"轨迹 {i+1}", c["raw"], roots[:, i].real, roots[:, i].imag, False) for i in range(roots.shape[1])]
        lines.append(("当前极点", c["orange"], result["poles"].real, result["poles"].imag, False))
        self.design_plots["poles"].set_data(lines)
        for key in ("magnitude", "phase"):
            self.design_plots[key].set_data([("回路", c["blue"], result["frequency"], result[key+"_db" if key == "magnitude" else "phase_deg"], False)])
        self.note.set(f"全部闭环特征根{'在' if result['stable'] else '未严格在'}单位圆内；采样周期 {result['config']['dt']:.6g}s。"+result["note"])

    def display_scan(self, result):
        self.scan = result
        c = self.colors
        self.scan_plot.set_data([(item["label"], c["blue"] if i == 0 else c["raw"], item["trace"].t, item["trace"].y, i != 0) for i, item in enumerate(result["scenarios"]) if item["trace"] is not None])
        self.table.delete(*self.table.get_children())
        for item in result["scenarios"]:
            st = item["stats"]
            shown = ["—" if st.get(key) is None else f"{st[key]:.5g}" for key in ("overshoot", "settling", "saturation")]
            self.table.insert("", "end", values=(item["label"]+("：失败 "+item["error"] if item.get("error") else ""), *shown))
        self.note.set(f"完成 {len(result['scenarios'])} 个工况，实际使用当前控制器、采样、限幅与测量链。"+result["note"])

    def export_design(self):
        if self.result is None:
            self.note.set("先计算并核对补偿方案。")
            return
        try:
            settings = {k: float(v.get()) for k, v in self.parameters.items()}
            if (settings != self.result["settings"] or self.mode.get() != self.result["mode"]
                    or asdict(self.get_config()) != self.result["config"]):
                raise ValueError("设置已变化，请重新计算后导出。")
        except ValueError as exc:
            self.note.set("未导出："+str(exc))
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", initialfile="digital_compensator.json")
        if path:
            try:
                r = self.result
                Path(path).write_text(json.dumps({"b": r["b"], "a": r["a"], "dt": r["config"]["dt"], "equation": "u[n]=(sum(b[i]*e[n-i])-sum(a[i]*u[n-i],i>=1))/a[0]", "note": r["note"]}, ensure_ascii=False, indent=2), encoding="utf-8")
            except OSError as exc:
                self.note.set("导出失败："+str(exc))

    def shutdown(self):
        self.closed = True
        self.cancel_event.set()
        if self._poll is not None:
            self.scheduler.after_cancel(self._poll)
            self._poll = None
