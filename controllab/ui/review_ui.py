"""Recorded closed-loop response review; every computation stays off the Tk thread."""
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

from controllab.core.control_core import Config, SimulationCancelled, MODELS, CONTROLLERS
from controllab.core.sample_metadata import validate_sequence, validate_transport_stats


class ReviewPanel(ttk.Frame):
    GOALS = {"balanced": "均衡", "low_overshoot": "少超调", "fast": "响应快", "smooth": "动作平稳"}

    def __init__(self, parent, plot_class, colors, font, status, get_recording,
                 on_import, on_capture, on_register, on_apply):
        super().__init__(parent)
        self.colors, self.status = colors, status
        self.get_recording, self.on_apply = get_recording, on_apply
        self.record = self.deployed_config = self.result = self.refinement = None
        self._generation, self._closed, self._worker = 0, False, None
        self._cancel, self._messages = None, queue.Queue()
        self.offset, self.initial_rate = tk.StringVar(value="0"), tk.StringVar(value="")
        self.confirmed = tk.BooleanVar(value=False)
        self.goal = tk.StringVar(value=self.GOALS["balanced"])
        self.data_note = tk.StringVar(value="先载入调控后的真实 t / u / y / r；使用原始 y 进行复盘。")
        self.config_note = tk.StringVar(value="尚未登记实机所用参数；应与采集这批数据时的固件设置一致。")
        self.note = tk.StringVar(value="先比较实测与原模型，再依据真实输入输出更新模型、搜索局部参数。")
        self.progress_note = tk.StringVar(value="等待实测记录与实机参数")
        top = ttk.Frame(self, style="Panel.TFrame", padding=12)
        self.setup_panel = top
        top.pack(fill="x", pady=(0, 10))
        records = ttk.Frame(top, style="Card.TFrame")
        records.pack(fill="x")
        ttk.Label(records, text="01  实测记录", style="Card.TLabel", font=(font, 11, "bold")).pack(side="left", padx=(0, 14))
        ttk.Button(records, text="使用当前记录", command=self.use_current_recording, style="Accent.TButton").pack(side="left")
        ttk.Button(records, text="导入 CSV", command=on_import).pack(side="left", padx=8)
        ttk.Button(records, text="去串口采集", command=on_capture).pack(side="left")
        ttk.Label(top, textvariable=self.data_note, style="Muted.TLabel", wraplength=1000).pack(fill="x", pady=(6, 10))
        setup = ttk.Frame(top, style="Card.TFrame")
        setup.pack(fill="x")
        ttk.Label(setup, text="02  实机设置", style="Card.TLabel", font=(font, 11, "bold")).pack(side="left", padx=(0, 14))
        ttk.Button(setup, text="登记控制页参数", command=on_register).pack(side="left")
        ttk.Button(setup, text="载入实机参数 JSON", command=self.load_config).pack(side="left", padx=8)
        ttk.Checkbutton(setup, text="已核对采集时的实机参数", variable=self.confirmed).pack(side="left")
        ttk.Label(top, textvariable=self.config_note, style="Muted.TLabel", wraplength=1000).pack(fill="x", pady=(6, 8))
        settings = ttk.Frame(top, style="Card.TFrame")
        settings.pack(fill="x")
        for label, variable in (("输出原点 y₀", self.offset), ("初始变化率（可留空）", self.initial_rate)):
            ttk.Label(settings, text=label, style="Card.TLabel").pack(side="left", padx=(0, 6))
            NumericInput(settings, variable, SliderRange(-10000, 10000, bend=.1), width=10).pack(
                side="left", padx=(0, 18))
        ttk.Label(settings, text="微调目标", style="Card.TLabel").pack(side="left", padx=(0, 6))
        ttk.Combobox(settings, textvariable=self.goal, values=list(self.GOALS.values()), width=12, state="readonly").pack(side="left")
        actions = ttk.Frame(self)
        self.action_panel = actions
        actions.pack(fill="x", pady=(0, 10))
        self.compare_button = ttk.Button(actions, text="比较实测与仿真", command=lambda: self.start("compare"), style="Accent.TButton")
        self.compare_button.pack(side="left")
        self.refine_button = ttk.Button(actions, text="计算微调建议", command=lambda: self.start("refine"))
        self.refine_button.pack(side="left", padx=8)
        ttk.Button(actions, text="取消", command=self.cancel, width=5).pack(side="left")
        self.apply_button = ttk.Button(actions, text="采用到控制页，准备下一轮", command=self.apply, state="disabled")
        self.apply_button.pack(side="left", padx=8)
        ttk.Button(actions, text="导出复盘", command=self.export).pack(side="right")
        self.progress_label = ttk.Label(self, textvariable=self.progress_note, foreground=colors["muted"])
        self.progress_label.pack(fill="x", pady=(0, 6))
        self.notebook = CachedNotebook(self)
        self.notebook.pack(fill="both", expand=True)
        output, control, residual, details = (ttk.Frame(self.notebook) for _ in range(4))
        for page, label in ((output, "响应：实测 / 仿真"), (control, "控制量：实测 / 仿真"),
                            (residual, "模型与实测的偏差"), (details, "参数变化与复盘依据")):
            self.notebook.add(page, text=label)
        self.output_plot = plot_class(output, "同一参考轨迹下的响应", "输出 y（原始单位）", include_zero=False)
        self.control_plot = plot_class(control, "实际施加量与模型控制量", "输入 u（原始单位）", include_zero=False)
        self.error_plot = plot_class(residual, "实测 y − 原模型 y", "输出偏差", include_zero=False)
        for plot in (self.output_plot, self.control_plot, self.error_plot):
            plot.pack(fill="both", expand=True)
        self.details_canvas = tk.Canvas(details, bg=colors["bg"], highlightthickness=0)
        scrollbar = ttk.Scrollbar(details, orient="vertical", command=self.details_canvas.yview)
        scrollbar.pack(side="right", fill="y")
        self.details_canvas.pack(side="left", fill="both", expand=True)
        self.details_canvas.configure(yscrollcommand=scrollbar.set)
        inner = ttk.Frame(self.details_canvas)
        window = self.details_canvas.create_window(0, 0, window=inner, anchor="nw")
        self.details_canvas.bind("<Configure>", lambda e: self.details_canvas.itemconfigure(window, width=e.width))
        inner.bind("<Configure>", lambda e: self.details_canvas.configure(scrollregion=self.details_canvas.bbox("all")))
        self.table = ttk.Treeview(inner, columns=("item", "before", "after"), show="headings", height=9)
        for key, title, width in (("item", "项目", 280), ("before", "采集时的实机参数 / 原模型", 290),
                                  ("after", "微调建议 / 更新模型", 290)):
            self.table.heading(key, text=title)
            self.table.column(key, width=width, stretch=True)
        self.table.pack(fill="x")
        self.detail_note = tk.StringVar()
        self.detail_label = ttk.Label(inner, textvariable=self.detail_note, background=colors["card"],
                                      foreground=colors["ink"], justify="left", padding=12, wraplength=900)
        self.detail_label.pack(fill="x", pady=(10, 0))
        inner.bind("<Configure>", lambda e: self.detail_label.configure(wraplength=max(300, e.width-24)), add="+")
        for widget in (self.table, inner, self.detail_label, self.details_canvas):
            widget.bind("<MouseWheel>", lambda e: self.details_canvas.yview_scroll(-int(e.delta/120), "units"))
        self.note_label = ttk.Label(self, textvariable=self.note, foreground=colors["muted"], wraplength=1000, justify="left")
        self.note_label.pack(fill="x", pady=(8, 0))
        self.compact_context = ttk.Frame(self, style="Panel.TFrame", padding=8)
        compact_labels = ttk.Frame(self.compact_context, style="Card.TFrame")
        compact_labels.pack(side="left", fill="x", expand=True)
        self.compact_data = ttk.Label(compact_labels, textvariable=self.data_note, style="Muted.TLabel", wraplength=700)
        self.compact_data.pack(fill="x")
        ttk.Button(self.compact_context, text="返回记录与实机设置", command=lambda: self.notebook.select(0)).pack(side="right", padx=(10, 0))
        self.compact_context.bind("<Configure>", lambda e: self.compact_data.configure(wraplength=max(200, e.width-220)))
        self.notebook.bind("<<NotebookTabChanged>>", self.toggle_health_layout, add="+")
        self.bind("<Configure>", lambda e: self.note_label.configure(wraplength=max(300, e.width-10)))
        for variable in (self.offset, self.initial_rate, self.goal, self.confirmed):
            variable.trace_add("write", lambda *_: self.invalidate("条件已改变，请重新计算复盘。"))
        self._poll_id = self.after(100, self.poll)

    def toggle_health_layout(self, event=None):
        health = getattr(self, "health_tab", None)
        compact = health is not None and self.notebook.select() == str(health)
        if compact == getattr(self, "_health_layout_compact", None):
            return
        if compact:
            for widget in (self.setup_panel, self.action_panel, self.progress_label, self.note_label):
                widget.pack_forget()
            self.compact_context.pack(fill="x", pady=(0, 8), before=self.notebook)
        elif self.compact_context.winfo_manager():
            self.compact_context.pack_forget()
            self.setup_panel.pack(fill="x", pady=(0, 10), before=self.notebook)
            self.action_panel.pack(fill="x", pady=(0, 10), before=self.notebook)
            self.progress_label.pack(fill="x", pady=(0, 6), before=self.notebook)
            self.note_label.pack(fill="x", pady=(8, 0), after=self.notebook)
        self._health_layout_compact = compact

    def invalidate(self, reason="记录已改变，请重新计算。"):
        self._generation += 1
        if hasattr(self, "health_panel"):
            self.health_panel.invalidate(reason)
        if self._cancel:
            self._cancel.set()
        self.result = self.refinement = None
        self.apply_button.configure(state="disabled")
        self.table.delete(*self.table.get_children())
        self.detail_note.set("")
        for plot in (self.output_plot, self.control_plot, self.error_plot):
            if plot.series:
                plot.set_data([])
        self.progress_note.set(reason)

    def set_recording(self, dataset):
        if dataset is None or dataset.get("u") is None or dataset.get("r") is None:
            self.note.set("缺少数据：复盘需要时间 t、实际输入 u、原始输出 y 和目标 r；请回数据处理映射这四列。")
            return False
        record = {"t": list(dataset["t"]), "y": list(dataset["signal"]), "u": list(dataset["u"]),
                  "r": list(dataset["r"]), "source": {"name": dataset.get("name", "实测记录")}}
        lengths = {len(record[key]) for key in ("t", "y", "u", "r")}
        if (len(lengths) != 1 or len(record["t"]) < 5 or
                any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                    for key in ("t", "y", "u", "r") for v in record[key]) or
                any(b <= a for a, b in zip(record["t"], record["t"][1:]))):
            self.note.set("记录需至少 5 点、各列等长且为有限数值，时间须严格递增。")
            return False
        try:
            sequence = validate_sequence(dataset.get("seq"), len(record["t"]))
            transport = validate_transport_stats(dataset.get("transport_stats"))
        except ValueError as exc:
            self.note.set("记录元数据无效："+str(exc))
            return False
        if sequence is not None:
            record["seq"] = sequence
        if transport is not None:
            record["source"]["transport_stats"] = transport
        self.invalidate()
        self.record = copy.deepcopy(record)
        self.confirmed.set(False)
        self.data_note.set(f"{record['source']['name']} / {len(record['t']):,} 点 / 原始 y、实际 u、目标 r 的独立快照")
        self.note.set("记录已载入。核对实机参数、输出原点和采样周期，再比较实测与仿真。")
        return True

    def use_current_recording(self):
        return self.set_recording(self.get_recording())

    def register_config(self, config, offset=0.0, confirmed=False):
        config = Config.from_dict(asdict(config))
        offset = float(offset)
        if not math.isfinite(offset):
            raise ValueError("输出原点必须是有限数值。")
        self.invalidate("实机参数已登记；导入对应记录后计算。")
        self.deployed_config = config
        self.offset.set(f"{offset:.12g}")
        self.confirmed.set(bool(confirmed))
        self.config_note.set(f"{MODELS[config.model]} / {CONTROLLERS[config.controller]} / Ts={config.dt:g} s / ±U={config.limit:g} / "
                             + (f"Kp={config.kp:g}, Ki={config.ki:g}, Kd={config.kd:g}" if config.controller == "pid" else
                                f"Qy={config.qy:g}, Qv={config.qv:g}, R={config.effort:g}"))
        return True

    def load_config(self):
        path = filedialog.askopenfilename(parent=self, filetypes=[("实机控制参数", "*.json")])
        if not path:
            return False
        try:
            config = Config.from_dict(json.loads(Path(path).read_text(encoding="utf-8-sig")))
            self.register_config(config)
            self.note.set("已载入参数。请核对这些数值确实用于本次采集，再勾选确认。")
            return True
        except (OSError, ValueError, TypeError) as exc:
            self.note.set("参数未载入：" + str(exc))
            return False

    def signature(self):
        return (id(self.record), None if self.deployed_config is None else json.dumps(asdict(self.deployed_config), sort_keys=True),
                self.offset.get(), self.initial_rate.get(), self.goal.get(), self.confirmed.get())

    def start(self, mode="compare"):
        if self._worker is not None:
            self.note.set("前一次计算正在结束，请稍候。")
            return False
        try:
            if mode not in ("compare", "refine"):
                raise ValueError("无效的复盘操作。")
            if self.deployed_config is None or self.record is None:
                raise ValueError("请先载入实测记录，并登记采集时实机所用参数。")
            if mode == "refine" and not self.confirmed.get():
                raise ValueError("请先核对并确认采集时的实机参数，才能计算微调。")
            config, record = copy.deepcopy(self.deployed_config), copy.deepcopy(self.record)
            offset = float(self.offset.get())
            rate = float(self.initial_rate.get()) if self.initial_rate.get().strip() else None
            goal = next(key for key, label in self.GOALS.items() if label == self.goal.get())
            record["source"]["device_config_confirmed"] = self.confirmed.get()
            record["initial_rate"] = rate
        except (ValueError, TypeError, StopIteration) as exc:
            self.note.set("尚未开始：" + str(exc))
            return False
        self.invalidate("正在比较…" if mode == "compare" else "正在更新模型并搜索局部参数…")
        generation, signature = self._generation, self.signature()
        token = self._cancel = threading.Event()
        self.compare_button.configure(state="disabled")
        self.refine_button.configure(state="disabled")
        def work():
            try:
                from controllab.core.response_review import compare_recording, refine_from_recording
                if mode == "compare":
                    result = compare_recording(record["t"], record["r"], record["y"], record["u"], config,
                                               offset=offset, initial_rate=rate, source=record["source"], cancel_event=token)
                else:
                    result = refine_from_recording(record, config, goal=goal, offset=offset, cancel_event=token,
                        progress=lambda update: self._messages.put((generation, "progress", update, signature)))
                self._messages.put((generation, mode, result, signature))
            except SimulationCancelled:
                self._messages.put((generation, "cancelled", None, signature))
            except Exception as exc:
                self._messages.put((generation, "error", str(exc), signature))
        self._worker = threading.Thread(target=work, daemon=True, name="response-review")
        self._worker.start()
        return True

    def cancel(self):
        self.invalidate("计算已取消。")

    def poll(self):
        if self._closed:
            return
        if self._worker is not None and not self._worker.is_alive():
            self._worker = None
            self.compare_button.configure(state="normal")
            self.refine_button.configure(state="normal")
        while True:
            try:
                generation, kind, value, signature = self._messages.get_nowait()
            except queue.Empty:
                break
            if generation != self._generation or signature != self.signature():
                continue
            if kind == "progress":
                stage = {"identification": "重辨识对象", "seed": "计算初始候选", "search": "比较局部参数"}.get(value.get("stage"), "计算")
                self.progress_note.set(f"{stage} / {value.get('tested', 0)} / {value.get('total', '—')} 组")
            elif kind in ("compare", "refine"):
                self.refinement = value if kind == "refine" else None
                self.result = value.before_replay if kind == "refine" else value
                self.render()
            elif kind == "error":
                self.note.set("计算未完成：" + value)
                self.progress_note.set("请检查采样周期、数据列和控制器条件。")
            elif kind == "cancelled":
                self.progress_note.set("计算已取消。")
        self._poll_id = self.after(100, self.poll)

    def render(self):
        result, refinement, c = self.result, self.refinement, self.colors
        t = result.t
        refined = refinement is not None and refinement.after_replay is not None
        original_label = "原参数 · 更新模型预测" if refined else "原参数 · 原模型仿真"
        response = [("目标 r", c["orange"], t, result.r, True), ("原实测 y", c["blue"], t, result.real_y, False),
                    (original_label, c["purple"], t, result.model_y, True)]
        controls = [("原实测 u", c["blue"], t, result.real_u, False), (original_label, c["purple"], t, result.model_u, True)]
        if refined:
            response.append(("候选参数 · 更新模型预测", c["green"], t, refinement.after_replay.model_y, False))
            controls.append(("候选参数 · 更新模型预测", c["green"], t, refinement.after_replay.model_u, False))
        self.output_plot.set_data(response)
        self.control_plot.set_data(controls)
        self.error_plot.set_data([("实测 − 模型", c["orange"], t, [a-b for a, b in zip(result.real_y, result.model_y)], False)])
        self.table.delete(*self.table.get_children())
        number = lambda value: "—" if value is None else f"{value:.6g}"
        self.table.insert("", "end", values=("输出模型偏差 RMSE", number(result.stats["output_rmse"]), ""))
        self.table.insert("", "end", values=("输入模型偏差 RMSE", number(result.stats["control_rmse"]), ""))
        self.table.insert("", "end", values=("原实测跟踪 RMSE", number(result.stats["real"]["rmse"]), "原记录保持不变"))
        self.table.insert("", "end", values=("模型预测跟踪 RMSE", number(result.stats["model"]["rmse"]),
            number(refinement.after_replay.stats["model"]["rmse"]) if refined else ""))
        config = self.deployed_config
        shape = ["tau"] if config.model in ("first", "position") else ["wn", "zeta"] if config.model == "second" else []
        controls = (["kp", "ki", "kd", "tf"] + (["inner_kp", "inner_ki", "rate_limit"] if config.cascade else [])
                    if config.controller == "pid" else ["qy", "qv", "effort"] + (["horizon", "smoothness"] if config.controller == "mpc" else []))
        labels = {"gain": "对象增益 K", "tau": "时间常数 τ / s", "wn": "自然频率 ωn / rad·s⁻¹", "zeta": "阻尼比 ζ",
                  "delay": "时延 / s", "dt": "采样周期 Ts / s", "limit": "实际输入限幅 ±U", "qy": "输出权重 Qy",
                  "qv": "变化率权重 Qv", "effort": "控制量权重 R", "smoothness": "变化量权重 Δu", "horizon": "预测步数 N"}
        for key in ["gain", *shape, "delay", "dt", "limit", *controls]:
            after = number(getattr(refinement.config, key)) if refinement else ""
            if refinement and key in refinement.changed_percent:
                after += f"  ({refinement.changed_percent[key]:+.3g}%)"
            self.table.insert("", "end", values=(labels.get(key, key), number(getattr(config, key)), after))
        if refinement:
            self.table.insert("", "end", values=("更新模型上的评分（小为好）", number(refinement.score_before), number(refinement.score_after)))
            self.progress_note.set(f"{refinement.reason} / 已比较 {refinement.tested_count} 组参数")
            self.detail_note.set(refinement.explanation + "\n\n" + "\n".join(refinement.warnings))
            self.apply_button.configure(state="normal" if refinement.status == "recommended" else "disabled")
        else:
            self.progress_note.set(f"实测与模型比较完成 / 输出偏差 RMSE {result.stats['output_rmse']:.5g}")
            self.detail_note.set(result.explanation + "\n\n" + "\n".join(result.warnings))
        self.note.set("原实测曲线保留本轮记录；候选曲线是更新模型预测。采用后需重新应用到设备并采集下一轮数据验证。")
        self.status.set("实测复盘计算完成；结果已显示在当前页。")

    def apply(self):
        if self.refinement is None or self.refinement.status != "recommended":
            return False
        if self.on_apply(self.refinement):
            self.note.set("已采用到控制页。实机参数登记仍保留本轮设置；实际改好设备后，再登记下一轮参数。")
            return True
        return False

    def export(self):
        if self.result is None:
            self.note.set("请先计算复盘结果。")
            return False
        path = filedialog.asksaveasfilename(parent=self, initialfile='controllab.core.response_review.json', defaultextension=".json", filetypes=[("复盘记录", "*.json")])
        if not path:
            return False
        try:
            payload = {"comparison": asdict(self.result), "refinement": None if self.refinement is None else asdict(self.refinement)}
            Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            self.note.set("复盘已导出：" + path)
            return True
        except (OSError, ValueError, TypeError) as exc:
            self.note.set("导出失败：" + str(exc))
            return False

    def report_payload(self):
        """Return the last computed comparison/refinement; never recompute."""
        if self.result is None:
            return None
        try:
            offset = float(self.offset.get())
        except (TypeError, ValueError):
            offset = 0.0
        try:
            rate = float(self.initial_rate.get()) if self.initial_rate.get().strip() else None
        except (TypeError, ValueError):
            rate = None
        return {"goal": self.goal.get(), "confirmed": bool(self.confirmed.get()),
                "offset": offset, "initial_rate": rate,
                "comparison": asdict(self.result),
                "refinement": None if self.refinement is None else asdict(self.refinement)}

    def state_payload(self):
        record = None
        if self.record is not None:
            record = {"t": self.record["t"], "signal": self.record["y"], "u": self.record["u"],
                      "r": self.record["r"], "name": self.record["source"]["name"]}
            if self.record.get("seq") is not None:
                record["seq"] = self.record["seq"]
            if self.record["source"].get("transport_stats") is not None:
                record["transport_stats"] = self.record["source"]["transport_stats"]
        return {"config": None if self.deployed_config is None else asdict(self.deployed_config), "record": record,
                "offset": float(self.offset.get()), "initial_rate": float(self.initial_rate.get()) if self.initial_rate.get().strip() else None,
                "confirmed": self.confirmed.get(), "goal": next(key for key, value in self.GOALS.items() if value == self.goal.get())}

    def restore_state(self, state):
        self.invalidate("已恢复复盘设置，请重新计算。")
        self.record = self.deployed_config = None
        self.confirmed.set(False)
        self.data_note.set("尚未选择复盘记录。")
        self.config_note.set("尚未登记实机所用参数。")
        state = state or {}
        if state.get("config") is not None:
            self.register_config(Config.from_dict(state["config"]), state.get("offset", 0), state.get("confirmed", False))
        if state.get("record") is not None:
            self.set_recording(state["record"])
        self.offset.set(str(state.get("offset", 0)))
        self.initial_rate.set("" if state.get("initial_rate") is None else str(state["initial_rate"]))
        self.goal.set(self.GOALS[state.get("goal", "balanced")])
        self.confirmed.set(bool(state.get("config") is not None and state.get("confirmed", False)))

    def shutdown(self):
        self._closed = True
        if self._cancel:
            self._cancel.set()
        if self._poll_id:
            self.after_cancel(self._poll_id)
