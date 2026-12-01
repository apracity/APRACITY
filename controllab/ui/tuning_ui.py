"""Model-based parameter recommendations, reviewed in the same application window."""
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


class TuningPanel(ttk.Frame):
    GOALS = {"balanced": "均衡", "low_overshoot": "少超调", "fast": "响应快", "smooth": "控制动作平稳"}

    def __init__(self, parent, plot_class, colors, font, status, get_source, get_config,
                 on_apply, on_undo, on_identify):
        super().__init__(parent)
        self.colors, self.status = colors, status
        self.get_source, self.get_config = get_source, get_config
        self.on_apply, self.on_undo = on_apply, on_undo
        self.result, self._source, self._captured_signature = None, None, None
        self._closed, self._generation, self._worker = False, 0, None
        self._cancel, self._messages = None, queue.Queue()
        self.goal = tk.StringVar(value=self.GOALS["balanced"])
        self.target, self.limit, self.duration = (tk.StringVar(value=value) for value in ("1", "3", "6"))
        self.source_note = tk.StringVar(value="在第 3 步完成 ARX 辨识或自动选出一阶模型，再搜索 PI / PID 参数。其他模型采用辨识页的控制器建议。")
        self.note = tk.StringVar(value="可按目标搜索一组较合适的 PI / PID 参数。LQR / MPC 的权重仍可在手动调试中比较。")
        self.progress_note = tk.StringVar(value="等待辨识结果")
        top = ttk.Frame(self, style="Panel.TFrame", padding=12)
        top.pack(fill="x", pady=(0, 10))
        title = ttk.Frame(top, style="Card.TFrame")
        title.pack(fill="x")
        ttk.Label(title, text="数据驱动参数推荐", style="Card.TLabel", font=(font, 12, "bold")).pack(side="left")
        ttk.Button(title, text="返回模型辨识", command=on_identify).pack(side="right")
        ttk.Label(top, textvariable=self.source_note, style="Muted.TLabel", wraplength=1040).pack(fill="x", pady=(7, 10))
        conditions = ttk.Frame(top, style="Card.TFrame")
        conditions.pack(fill="x")
        ttk.Label(conditions, text="调节目标", style="Card.TLabel").pack(side="left", padx=(0, 6))
        ttk.Combobox(conditions, textvariable=self.goal, values=list(self.GOALS.values()), state="readonly", width=13).pack(side="left")
        for title_text, var, limits in (
            ("增量目标", self.target, SliderRange(-10000, 10000, bend=.4)),
            ("实际输入限幅 ±U", self.limit, SliderRange(.001, 10000, bend=.1)),
            ("评价时长 / s", self.duration, SliderRange(.1, 120, .1)),
        ):
            ttk.Label(conditions, text=title_text, style="Card.TLabel").pack(side="left", padx=(14, 5))
            NumericInput(conditions, var, limits).pack(side="left")
        actions = ttk.Frame(top, style="Card.TFrame")
        actions.pack(fill="x", pady=(10, 0))
        self.start_button = ttk.Button(actions, text="计算推荐参数", command=self.start, style="Accent.TButton")
        self.start_button.pack(side="left")
        ttk.Button(actions, text="取消", command=self.cancel, width=6).pack(side="left", padx=8)
        self.apply_button = ttk.Button(actions, text="采用推荐并比较", command=self.apply_recommendation, state="disabled")
        self.apply_button.pack(side="left")
        self.undo_button = ttk.Button(actions, text="撤销采用", command=self.undo, state="disabled")
        self.undo_button.pack(side="left", padx=8)
        ttk.Button(actions, text="导出推荐结果", command=self.export).pack(side="right")
        ttk.Label(actions, textvariable=self.progress_note, style="Muted.TLabel").pack(side="left", padx=8)
        plots = CachedNotebook(self)
        plots.pack(fill="both", expand=True)
        response_page, input_page, metrics_page = ttk.Frame(plots), ttk.Frame(plots), ttk.Frame(plots)
        plots.add(response_page, text="跟踪效果：原参数 / 推荐参数")
        plots.add(input_page, text="控制量：是否更平稳 / 是否饱和")
        plots.add(metrics_page, text="参数、指标与推荐依据")
        self.metrics_canvas = tk.Canvas(metrics_page, bg=colors["bg"], highlightthickness=0)
        metrics_scroll = ttk.Scrollbar(metrics_page, orient="vertical", command=self.metrics_canvas.yview)
        metrics_scroll.pack(side="right", fill="y")
        self.metrics_canvas.pack(side="left", fill="both", expand=True)
        self.metrics_canvas.configure(yscrollcommand=metrics_scroll.set)
        self.metrics_inner = ttk.Frame(self.metrics_canvas)
        metrics_window = self.metrics_canvas.create_window((0, 0), window=self.metrics_inner, anchor="nw")
        self.metrics_inner.bind("<Configure>", lambda event: self.metrics_canvas.configure(scrollregion=self.metrics_canvas.bbox("all")))
        self.metrics_canvas.bind("<Configure>", lambda event: self.metrics_canvas.itemconfigure(metrics_window, width=event.width))
        self.table = ttk.Treeview(self.metrics_inner, columns=("metric", "before", "after"), show="headings", height=4)
        for key, title_text, width in (("metric", "对比项目", 270), ("before", "原 PID 参数", 300), ("after", "推荐 PI / PID 参数", 300)):
            self.table.heading(key, text=title_text)
            self.table.column(key, width=width, stretch=True)
        self.table.pack(fill="x")
        self.detail_note = tk.StringVar()
        self.detail_text = ttk.Label(self.metrics_inner, textvariable=self.detail_note, background=colors["card"],
                                     foreground=colors["ink"], font=(font, 10), wraplength=1040, justify="left", padding=12)
        self.detail_text.pack(fill="x", pady=(10, 0))
        self.metrics_inner.bind("<Configure>", lambda event: self.detail_text.configure(wraplength=max(300, event.width-24)), add="+")
        for widget in (self.metrics_canvas, self.table, self.detail_text, self.metrics_inner):
            widget.bind("<MouseWheel>", self.scroll_metrics)
        self.response_plot = plot_class(response_page, "相同模型、目标与限幅下的对比", "增量输出", height=230)
        self.response_plot.pack(fill="both", expand=True)
        self.control_plot = plot_class(input_page, "控制动作对比", "实际输入 u", height=230)
        self.control_plot.pack(fill="both", expand=True)
        self.note_label = ttk.Label(self, textvariable=self.note, wraplength=1040, foreground=colors["muted"], justify="left")
        self.note_label.pack(side="bottom", fill="x", pady=(10, 0), before=plots)
        self.bind("<Configure>", lambda event: self.note_label.configure(wraplength=max(400, event.width-10)))
        for var in (self.goal, self.target, self.limit, self.duration):
            var.trace_add("write", lambda *_: self.invalidate("条件已修改，请重新计算。"))
        self._poll_id = self.after(120, self.poll)

    def signature(self):
        source = self.get_source()
        return (id(source.get("result")), source.get("processed", False),
                self.goal.get(), self.target.get(), self.limit.get(), self.duration.get(),
                json.dumps(asdict(self.get_config()), sort_keys=True))

    def refresh_source(self):
        source = self.get_source()
        result = source.get("result")
        if result is not (self._source or {}).get("result"):
            self.invalidate("辨识结果已更新，请重新计算。")
            self._source = source
            if result:
                number = lambda value: "—" if value is None else f"{value:.5g}"
                self.source_note.set(f"依据：{source.get('name', '采样记录')} / K {number(result.gain)} / "
                                     f"τ {number(result.tau)} s / 增量坐标 Δy = y − {number(result.offset)}。")
                try:
                    config = self.get_config()
                    self.limit.set(str(config.limit))
                    self.target.set(str(config.target if config.target else 1.0))
                    if result.tau is not None:
                        duration = min(120.0, 60000*result.stats["dt"], max(1.0, 7*result.tau+result.delay))
                        self.duration.set(f"{duration:.9g}")
                except (ValueError, TypeError):
                    pass
            else:
                self.source_note.set("缺少有效辨识结果。第 1 步采集、第 2 步处理、第 3 步辨识；一阶对象可在此搜索 PI / PID。")
        if self._captured_signature is not None:
            try:
                changed = self.signature() != self._captured_signature
            except (ValueError, TypeError):
                changed = True
            if changed:
                self.invalidate("数据、模型或控制条件已改变，请重新计算，避免采用过期结果。")

    def invalidate(self, reason="条件已修改，请重新计算。"):
        had_result = self.result is not None
        self._generation += 1
        if self._cancel:
            self._cancel.set()
        self.result, self._captured_signature = None, None
        self.apply_button.configure(state="disabled")
        self.progress_note.set(reason)
        if had_result:
            self.table.delete(*self.table.get_children())
            self.response_plot.set_data([])
            self.control_plot.set_data([])
            self.detail_note.set("")

    def scroll_metrics(self, event):
        self.metrics_canvas.yview_scroll(-int(event.delta / 120), "units")
        return "break"

    def evaluation_config(self, source):
        model = source.get("result")
        if model is None:
            raise ValueError("请先完成 ARX 模型辨识；仅有目标 r 不能推荐控制参数。")
        if model.stats.get("method") == "auto" and model.stats.get("model_kind") != "first":
            raise ValueError("当前是多状态模型，请返回第 3 步一键采用其对应的模型与控制器建议。")
        if source.get("processed"):
            raise ValueError("自动推荐需要用原始 y 辨识的模型，请取消第 3 步的“使用处理后的 y”后重新辨识。")
        base = copy.deepcopy(self.get_config())
        base.controller, base.model, base.cascade = "pid", "first", False
        base.gain, base.tau, base.delay = model.gain, model.tau, model.delay
        base.dt = model.stats["dt"]
        base.signal, base.noise, base.disturbance = "step", 0.0, 0.0
        base.target, base.limit, base.duration = float(self.target.get()), float(self.limit.get()), float(self.duration.get())
        return base.validate()

    def start(self):
        self.refresh_source()
        if self._worker is not None:
            self.progress_note.set("前一次计算正在结束，请稍候再运行。")
            return False
        try:
            source = self.get_source()
            config = self.evaluation_config(source)
            goal = next(key for key, value in self.GOALS.items() if value == self.goal.get())
            snapshot = self.signature()
        except (ValueError, TypeError, StopIteration, KeyError) as exc:
            self.note.set("无法推荐：" + str(exc))
            self.status.set("参数推荐未开始：" + str(exc))
            return False
        self.invalidate("正在搜索并比较候选参数…")
        generation = self._generation
        self._captured_signature = snapshot
        self._cancel = threading.Event()
        token = self._cancel
        self.start_button.configure(state="disabled")
        self.table.delete(*self.table.get_children())
        self.response_plot.set_data([])
        self.control_plot.set_data([])
        self.detail_note.set("")
        self.note.set("根据当前一阶模型计算，所有候选使用相同目标、采样周期、时长和实际限幅。搜索在后台执行。")
        model = copy.deepcopy(source["result"])
        self._result_source = dict(source)
        def work():
            try:
                from controllab.core.auto_tuning import recommend_controller
                result = recommend_controller(model, config, goal=goal, cancel_event=token,
                    progress=lambda update: self._messages.put((generation, "progress", update)))
                self._messages.put((generation, "done", result))
            except SimulationCancelled:
                self._messages.put((generation, "cancelled", None))
            except Exception as exc:
                self._messages.put((generation, "error", str(exc)))
        self._worker = threading.Thread(target=work, daemon=True, name="parameter-recommendation")
        self._worker.start()
        return True

    def cancel(self):
        self.invalidate("已取消推荐；当前控制参数未修改。")

    def poll(self):
        if self._closed:
            return
        self.refresh_source()
        try:
            while True:
                generation, kind, value = self._messages.get_nowait()
                if kind != "progress":
                    self._worker = None
                    self.start_button.configure(state="normal")
                if generation != self._generation:
                    continue
                if kind == "progress":
                    self.progress_note.set(f"已比较 {value.get('tested', 0)} / {value.get('total', '—')} 组")
                elif kind == "done":
                    self.accept_result(value)
                elif kind == "error":
                    self.note.set("无法推荐：" + value)
                    self.progress_note.set("未生成推荐，请检查数据或评价条件。")
                    self.status.set("参数推荐未完成：" + value)
        except queue.Empty:
            pass
        self._poll_id = self.after(120, self.poll)

    def accept_result(self, result):
        self.result = result
        self.apply_button.configure(state="normal")
        before, after = result.before_stats, result.after_stats
        def fmt(stats, key, suffix=""):
            value = stats.get(key)
            return "—" if value is None else f"{value:.4g}{suffix}"
        old = self.evaluation_config(self._result_source)
        rows = [("Kp / Ki / Kd", f"{old.kp:.5g} / {old.ki:.5g} / {old.kd:.5g}",
                 f"{result.config.kp:.5g} / {result.config.ki:.5g} / {result.config.kd:.5g}"),
                ("目标评分（越低越好）", "—" if result.before_score is None else f"{result.before_score:.5g}", f"{result.after_score:.5g}"),
                ("超调 / 末段平均误差", f"{fmt(before, 'overshoot', '%')} / {fmt(before, 'tail_error')}", f"{fmt(after, 'overshoot', '%')} / {fmt(after, 'tail_error')}"),
                ("调节时间 / 饱和占比", f"{fmt(before, 'settling', ' s')} / {fmt(before, 'saturation', '%')}", f"{fmt(after, 'settling', ' s')} / {fmt(after, 'saturation', '%')}")]
        for row in rows:
            self.table.insert("", "end", values=row)
        colors, tr = self.colors, result.recommended
        response = [("目标", colors["orange"], tr.t, tr.r, True), ("推荐输出", colors["blue"], tr.t, tr.y, False)]
        controls = [("推荐控制量", colors["blue"], tr.t, tr.u, False)]
        if result.baseline is not None:
            base = result.baseline
            response.append(("原 PID 输出", colors["purple"], base.t, base.y, True))
            controls.append(("原 PID 控制量", colors["purple"], base.t, base.u, True))
        self.response_plot.set_data(response)
        self.control_plot.set_data(controls)
        self.progress_note.set(f"已比较 {result.tested_count} 组；参数尚未采用")
        details = result.explanation + "\n" + "\n".join(result.warnings)
        self.detail_note.set(details)
        self.metrics_canvas.yview_moveto(0)
        self.note.set("这是当前模型、目标和候选范围内的推荐，尚未写入设备。\n"
                      "先比较响应与控制量，再采用到仿真；完整指标和依据见上方第三个标签。")
        self.status.set("推荐已计算。请先比较曲线，再决定是否采用到仿真。")

    def apply_recommendation(self):
        self.refresh_source()
        if self.result is None:
            self.status.set("请先重新计算有效推荐。")
            return False
        if self.on_apply(self.result, self._result_source):
            self._captured_signature = self.signature()
            self.apply_button.configure(state="disabled")
            self.undo_button.configure(state="normal")
            self.progress_note.set("已采用到本地仿真；可撤销")
            return True
        return False

    def undo(self):
        if self.on_undo():
            self.undo_button.configure(state="disabled")
            self._captured_signature = self.signature() if self.result is not None else None
            self.apply_button.configure(state="normal" if self.result is not None else "disabled")
            self.progress_note.set("已恢复采用前的控制参数")

    def export(self):
        self.refresh_source()
        if self.result is None:
            self.status.set("请先生成有效推荐结果。")
            return
        path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", initialfile="parameter_recommendation.json", filetypes=[("推荐结果", "*.json")])
        if not path:
            return
        result = self.result
        data = {"source": self._result_source.get("name"), "goal": result.goal, "config": asdict(result.config),
                "offset": self._result_source["result"].offset, "before": result.before_stats, "after": result.after_stats,
                "before_score": result.before_score, "after_score": result.after_score, "tested_count": result.tested_count,
                "explanation": result.explanation, "warnings": result.warnings, "adopted_to_hardware": False}
        try:
            Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            self.status.set("已导出推荐参数、比较指标与适用条件。")
        except (ValueError, OSError) as exc:
            self.status.set("导出推荐失败：" + str(exc))

    def shutdown(self):
        self._closed = True
        self.cancel()
        self.after_cancel(self._poll_id)
