"""Reviewable frequency checks without blocking the control workspace."""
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
from controllab.ui.cached_notebook import CachedNotebook

from controllab.core.control_core import SimulationCancelled
from controllab.ui.frequency_plot import FrequencyPlot


def format_metric(value, suffix="", empty="未定义"):
    if value is None:
        return empty
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("体检指标必须是有限数值或空值。")
    return f"{value:.4g}{suffix}"


class FrequencyPanel(ttk.Frame):
    """Accepts a validated Config snapshot, never changes controller parameters."""

    def __init__(self, parent, plot_class, colors, font, status, get_config, on_control):
        super().__init__(parent)
        self.colors, self.font, self.status = colors, font, status
        self.get_config, self.on_control = get_config, on_control
        self.result, self.analyzed_config = None, None
        self._generation, self._worker_generation = 0, None
        self._worker, self._cancel, self._captured_signature = None, None, None
        self._messages, self._closed = queue.Queue(), False
        self.progress_note = tk.StringVar(value="先运行时域仿真，再分析同一组控制参数。")
        self.note = tk.StringVar(value="频域体检使用当前模型和采样实现。名义稳定性、采样与时延条件可一起检查；实际限幅、噪声和设备差异仍需实测。")
        style = ttk.Style(self)
        style.configure("Frequency.TButton", padding=(8, 5), font=(font, 9))
        style.configure("Frequency.Accent.TButton", padding=(8, 5), font=(font, 9, "bold"))
        top = ttk.Frame(self, style="Panel.TFrame", padding=(9, 6))
        top.pack(fill="x", pady=(0, 8))
        heading = ttk.Frame(top, style="Card.TFrame")
        heading.pack(fill="x")
        ttk.Label(heading, text="控制参数 · 频域体检", style="Card.TLabel", font=(font, 12, "bold")).pack(side="left")
        actions = ttk.Frame(top, style="Card.TFrame")
        actions.pack(fill="x", pady=(4, 0))
        self.start_button = ttk.Button(actions, text="分析当前控制参数", command=self.start, style="Frequency.Accent.TButton")
        self.start_button.pack(side="left")
        self.cancel_button = ttk.Button(actions, text="取消", command=self.cancel, width=5, style="Frequency.TButton")
        self.cancel_button.pack(side="left", padx=6)
        ttk.Button(actions, text="导出体检 JSON", command=self.export_json, style="Frequency.TButton").pack(side="left")
        ttk.Button(actions, text="导出当前图 SVG", command=self.export_svg, style="Frequency.TButton").pack(side="left", padx=6)
        ttk.Button(actions, text="返回时域", command=on_control, style="Frequency.TButton").pack(side="right")
        self.progress_label = ttk.Label(top, textvariable=self.progress_note, style="Muted.TLabel", wraplength=950)
        self.progress_label.pack(fill="x", pady=(5, 0))
        cards = ttk.Frame(self)
        cards.pack(fill="x", pady=(0, 8))
        self.metric_values, self.metric_states, self.metric_cards = {}, {}, {}
        metric_titles = (("pm", "相位裕度 PM"), ("gm", "增益裕度 GM"), ("bw", "闭环带宽"),
                         ("ratio", "采样频率 / 带宽"), ("ms", "灵敏度峰值 Ms"), ("stable", "名义闭环稳定性"))
        for index, (key, title) in enumerate(metric_titles):
            cards.columnconfigure(index, weight=1, uniform="frequency-cards")
            card = ttk.Frame(cards, style="Panel.TFrame", padding=(7, 5))
            card.grid(row=0, column=index, sticky="nsew", padx=(0 if index == 0 else 5, 0))
            ttk.Label(card, text=title, style="Muted.TLabel", font=(font, 8)).pack(anchor="w")
            value, state = tk.StringVar(value="—"), tk.StringVar(value="等待分析")
            ttk.Label(card, textvariable=value, style="Card.TLabel", font=("Consolas", 15, "bold")).pack(anchor="w", pady=(3, 0))
            ttk.Label(card, textvariable=state, style="Muted.TLabel", font=(font, 8)).pack(anchor="w")
            self.metric_values[key], self.metric_states[key], self.metric_cards[key] = value, state, card
        self.tabs = CachedNotebook(self)
        self.tabs.pack(fill="both", expand=True)
        self.plots, self.plot_pages = {}, {}
        plot_specs = (("magnitude", "开环幅频", "开环 L(z) 幅值", "dB"),
                      ("phase", "开环相频", "开环 L(z) 相位（展开）", "°"),
                      ("sensitivity", "灵敏度 / 跟踪", "灵敏度 S 与参考跟踪通道", "dB"),
                      ("poles", "z 平面极点", "离散极点与零点 · × 极点 / ○ 零点", ""))
        for key, title, plot_title, unit in plot_specs:
            page = ttk.Frame(self.tabs)
            self.tabs.add(page, text=title)
            plot = FrequencyPlot(page, plot_title, unit, poles=key == "poles", colors=colors)
            plot.pack(fill="both", expand=True)
            self.plots[key], self.plot_pages[key] = plot, page
        detail_page = ttk.Frame(self.tabs)
        self.tabs.add(detail_page, text="交越、依据与适用条件")
        self.details_canvas = tk.Canvas(detail_page, background=colors["bg"], highlightthickness=0)
        scrollbar = ttk.Scrollbar(detail_page, orient="vertical", command=self.details_canvas.yview)
        scrollbar.pack(side="right", fill="y")
        self.details_canvas.pack(side="left", fill="both", expand=True)
        self.details_canvas.configure(yscrollcommand=scrollbar.set)
        self.details_inner = ttk.Frame(self.details_canvas)
        self._details_window = self.details_canvas.create_window((0, 0), window=self.details_inner, anchor="nw")
        self.details_inner.bind("<Configure>", lambda event: self.details_canvas.configure(scrollregion=self.details_canvas.bbox("all")))
        self.details_canvas.bind("<Configure>", self._resize_details)
        self.detail_note = tk.StringVar(value="分析后会列出全部交越与计算条件。无交越与不适用会明确区分。")
        self.detail_label = ttk.Label(self.details_inner, textvariable=self.detail_note, style="Card.TLabel", justify="left", padding=12, wraplength=900)
        self.detail_label.pack(fill="x")
        self.crossing_table = ttk.Treeview(self.details_inner, columns=("kind", "f", "phase", "margin"), show="headings", height=6)
        for key, title, width in (("kind", "交越类型", 150), ("f", "频率 / Hz", 150), ("phase", "相位 / °", 150), ("margin", "对应裕度", 220)):
            self.crossing_table.heading(key, text=title)
            self.crossing_table.column(key, width=width, stretch=True)
        self.crossing_table.pack(fill="x", pady=(8, 0))
        for widget in (self.details_canvas, self.details_inner, self.detail_label, self.crossing_table):
            widget.bind("<MouseWheel>", self._scroll_details)
        self.note_label = ttk.Label(self, textvariable=self.note, foreground=colors["muted"], wraplength=950, justify="left")
        self.note_label.pack(fill="x", pady=(7, 0))
        self._layout_state = (None, None)
        self.bind("<Configure>", self._resize)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self._poll_id = self.after(100, self.poll)

    def _resize(self, event):
        if event.widget is self:
            width = max(260, event.width-18)
            compact = event.height < 550
            old_width, was_compact = self._layout_state
            if width != old_width:
                self.progress_label.configure(wraplength=width)
                self.note_label.configure(wraplength=width)
            if compact != was_compact:
                if compact:
                    self.note_label.pack_forget()
                elif not self.note_label.winfo_manager():
                    self.note_label.pack(fill="x", pady=(7, 0), before=self.tabs)
            self._layout_state = (width, compact)

    def _resize_details(self, event):
        self.details_canvas.itemconfigure(self._details_window, width=event.width)
        self.detail_label.configure(wraplength=max(240, event.width-24))

    def _scroll_details(self, event):
        self.details_canvas.yview_scroll(-int(event.delta/120), "units")
        return "break"

    def signature(self):
        config = self.get_config().validate()
        return json.dumps(asdict(config), sort_keys=True, allow_nan=False)

    def refresh_config(self):
        if self._captured_signature is None:
            return
        try:
            changed = self.signature() != self._captured_signature
        except (TypeError, ValueError):
            changed = True
        if changed:
            self.invalidate("控制参数已改变。图中保留上次曲线，请重新分析后再比较或导出。")

    def invalidate(self, reason="控制条件已改变，请重新分析。"):
        self._generation += 1
        if self._cancel:
            self._cancel.set()
        self.result, self.analyzed_config, self._captured_signature = None, None, None
        self.progress_note.set(reason)
        for state in self.metric_states.values():
            state.set("待重新分析")

    def start(self):
        if self._closed:
            return False
        if self._worker is not None:
            self.progress_note.set("上一次分析正在结束，请稍候。")
            return False
        try:
            config = copy.deepcopy(self.get_config()).validate()
            snapshot = json.dumps(asdict(config), sort_keys=True, allow_nan=False)
        except (TypeError, ValueError) as exc:
            self.invalidate("参数无效，频域分析未开始。")
            self.status.set("频域分析未开始："+str(exc))
            return False
        self.invalidate("正在后台计算离散响应、全部交越与极点…")
        generation = self._generation
        self._captured_signature, self._request_config = snapshot, config
        self._cancel = threading.Event()
        token = self._cancel
        self.start_button.configure(state="disabled")
        def work():
            try:
                from controllab.core.frequency_analysis import analyze_frequency
                result = analyze_frequency(config, cancel_event=token)
                self._messages.put((generation, "done", result))
            except SimulationCancelled:
                self._messages.put((generation, "cancelled", None))
            except Exception as exc:
                self._messages.put((generation, "error", str(exc)))
        self._worker_generation = generation
        self._worker = threading.Thread(target=work, daemon=True, name="frequency-analysis")
        self._worker.start()
        return True

    def cancel(self):
        self.invalidate("已取消分析。图中保留上次曲线；当前控制参数未修改。")

    def poll(self):
        if self._closed:
            return
        self.refresh_config()
        try:
            while True:
                generation, kind, value = self._messages.get_nowait()
                if generation == self._worker_generation:
                    self._worker, self._worker_generation = None, None
                    self.start_button.configure(state="normal")
                if generation != self._generation:
                    continue
                if kind == "done":
                    try:
                        self.accept_result(value, self._request_config)
                    except (TypeError, ValueError, KeyError, AttributeError) as exc:
                        self.invalidate("分析结果无效，请检查模型后重试。")
                        self.status.set("无法显示频域结果："+str(exc))
                elif kind == "error":
                    self.invalidate("分析未完成，请检查模型与参数。")
                    self.status.set("频域分析未完成："+value)
        except queue.Empty:
            pass
        self._poll_id = self.after(100, self.poll)

    def accept_result(self, result, config=None):
        # Validate before mutating widgets, including metrics not drawn in plots.
        json.dumps(asdict(result), allow_nan=False)
        config = copy.deepcopy(config if config is not None else self.get_config()).validate()
        stats, f, p = result.stats, result.f_hz, self.colors
        for values in (result.magnitude_db, result.phase_deg, result.sensitivity_db, result.closed_loop_db):
            if values and len(values) != len(f):
                raise ValueError("频域曲线长度不一致。")
        def status_empty(key):
            state = stats.get(key+"_margin_status")
            return {"not_applicable": "不适用", "coverage_limited": "范围受限", "continuum": "连续交越"}.get(state, "无交越")
        stable = stats.get("closed_loop_stable")
        if stable is not None and type(stable) is not bool:
            raise ValueError("名义稳定性状态应为布尔值或空值。")
        metric_values = {
            "pm": format_metric(stats.get("phase_margin_deg"), "°", status_empty("phase")),
            "gm": format_metric(stats.get("gain_margin_db"), " dB", status_empty("gain")),
            "bw": format_metric(stats.get("bandwidth_hz"), " Hz"),
            "ratio": format_metric(stats.get("fs_over_bandwidth"), " ×"),
            "ms": format_metric(stats.get("ms")),
            "stable": "名义稳定" if stable is True else "不稳定" if stable is False else "未判定",
        }
        curves = {
            "magnitude": [("开环 |L|", p["blue"], f, result.magnitude_db, False)] if result.magnitude_db else [],
            "phase": [("开环相位", p["purple"], f, result.phase_deg, False)] if result.phase_deg else [],
            "sensitivity": [], "poles": [],
        }
        for name, color, values, dashed in (("灵敏度 |S|", p["orange"], result.sensitivity_db, False), ("参考→输出", p["blue"], result.closed_loop_db, True)):
            if values:
                curves["sensitivity"].append((name, color, f, values, dashed))
        closed_pole_name = "终端 LQR 参照极点" if result.method == "mpc_terminal_lqr" else "完整闭环极点"
        open_pole_name = "对象极点" if result.method in ("lqr_state_feedback", "mpc_terminal_lqr") else "回路 L 极点"
        for name, color, values, zeros in ((open_pole_name, p["raw"], result.open_loop_poles, False), (closed_pole_name, p["blue"], result.closed_loop_poles, False), ("回路 L 零点", p["purple"], result.zeros, True)):
            if values:
                curves["poles"].append((name, color, [v[0] for v in values], [v[1] for v in values], zeros))
        for key, series in curves.items():
            self.plots[key].set_data(series)
        for key, value in metric_values.items():
            self.metric_values[key].set(value)
        for key, value in (("pm", "全部增益交越"), ("gm", "全部相位交越"), ("bw", "参考→输出 −3 dB"),
                           ("ratio", "fs = "+format_metric(stats.get("fs_hz"), " Hz")), ("ms", "峰值线性倍数"),
                           ("stable", "离散极点 |z| < 1" if stable is not None else "见方法适用条件")):
            self.metric_states[key].set(value)
        for key, statistic in (("pm", "phase_margin_status"), ("gm", "gain_margin_status")):
            if stats.get(statistic) == "coverage_limited":
                self.metric_states[key].set("未完成全部交越搜索")
            elif stats.get(statistic) == "not_applicable":
                self.metric_states[key].set("本方法不计算经典裕度")
            elif stats.get(statistic) == "continuum":
                self.metric_states[key].set("单值裕度不适用")
        self.crossing_table.delete(*self.crossing_table.get_children())
        for row in stats.get("gain_crossings", []):
            self.crossing_table.insert("", "end", values=("增益交越 |L|=1", format_metric(row.get("frequency_hz")), format_metric(row.get("phase_deg")), format_metric(row.get("phase_margin_deg"), "°")))
        for row in stats.get("phase_crossings", []):
            self.crossing_table.insert("", "end", values=("相位交越", format_metric(row.get("frequency_hz")), format_metric(row.get("phase_deg")), format_metric(row.get("gain_margin_db"), " dB")))
        inner = stats.get("inner_loop", {})
        for row in inner.get("gain_crossings", []):
            self.crossing_table.insert("", "end", values=("速度内环增益交越", format_metric(row.get("frequency_hz")), format_metric(row.get("phase_deg")), format_metric(row.get("phase_margin_deg"), "°")))
        for row in inner.get("phase_crossings", []):
            self.crossing_table.insert("", "end", values=("速度内环相位交越", format_metric(row.get("frequency_hz")), format_metric(row.get("phase_deg")), format_metric(row.get("gain_margin_db"), " dB")))
        if not self.crossing_table.get_children():
            self.crossing_table.insert("", "end", values=("无交越或不适用", "—", "—", "见下述条件"))
        frequencies = f"{f[0]:.5g} ～ {f[-1]:.5g} Hz" if f else "此方法未计算 SISO 频率曲线"
        inner_details = ""
        if inner:
            inner_stable = inner.get("closed_loop_stable")
            stability_text = "名义稳定" if inner_stable is True else "不稳定" if inner_stable is False else "未判定"
            inner_details = ("\n速度内环：PM "+format_metric(inner.get("phase_margin_deg"), "°", "无交越")
                             +"，GM "+format_metric(inner.get("gain_margin_db"), " dB", "无交越")
                             +"；速度闭环 "+stability_text+"。全部内环交越同时列在下表。\n")
        details = (f"计算方法：{result.method}\n频率范围：{frequencies}\n"
                   f"采样频率 fs：{format_metric(stats.get('fs_hz'), ' Hz')}；奈奎斯特频率 fs / 2。\n"
                   f"实际对象时延：{format_metric(stats.get('delay_s'), ' s')}。\n"
                   "z 平面采用采样周期 Ts 的离散极点；单位圆是名义离散稳定性的边界。\n\n"
                   "PID / 串级图中回路 L 极点与零点属于测量反馈返回比，参考跟踪通道的零点可能不同；完整闭环极点保留内部状态。\n\n"
                   +inner_details+result.explanation+"\n\n"+"\n".join(result.warnings))
        self.detail_note.set(details)
        self.details_canvas.yview_moveto(0)
        self.result, self.analyzed_config = result, config
        self._captured_signature = json.dumps(asdict(config), sort_keys=True, allow_nan=False)
        self.progress_note.set("当前参数分析完成。无交越不等于无限裕度；名义稳定性单独判断。")
        self.note.set("将频域结果与时域响应、真实采样条件一起检查。完整交越、s / z 域对应关系与限制见“交越、依据与适用条件”。")
        self.status.set("频域体检已完成；当前控制参数未修改。")

    def export_json(self, path=None):
        self.refresh_config()
        if self.result is None or self.analyzed_config is None:
            self.status.set("请先分析当前参数，再导出体检结果。")
            return False
        if path is None:
            path = filedialog.asksaveasfilename(parent=self, defaultextension=".json", initialfile="frequency_health.json", filetypes=[("体检 JSON", "*.json")])
        if not path:
            return False
        try:
            payload = {"schema_version": 1, "config": asdict(self.analyzed_config), "analysis": asdict(self.result), "adopted_to_hardware": False}
            Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            self.status.set("已导出频域体检、当前参数及适用条件。")
            return True
        except (OSError, ValueError, TypeError) as exc:
            self.status.set("导出体检失败："+str(exc))
            return False

    def export_svg(self, path=None):
        self.refresh_config()
        if self.result is None or self.analyzed_config is None:
            self.status.set("请先分析当前参数，再导出图像。")
            return False
        selected = self.tabs.select()
        key = next((key for key, page in self.plot_pages.items() if str(page) == selected), None)
        if key is None:
            self.status.set("请先选中幅频、相频、灵敏度或极点图，再导出 SVG。")
            return False
        if path is None:
            path = filedialog.asksaveasfilename(parent=self, defaultextension=".svg", initialfile="frequency_"+key+".svg", filetypes=[("SVG 矢量图", "*.svg")])
        if not path:
            return False
        try:
            Path(path).write_text(self.plots[key].to_svg(), encoding="utf-8")
            self.status.set("已导出当前频域图 SVG。")
            return True
        except (OSError, ValueError) as exc:
            self.status.set("导出频域图失败："+str(exc))
            return False

    def _on_destroy(self, event):
        if event.widget is self:
            self.shutdown()

    def shutdown(self):
        if self._closed:
            return
        self._closed = True
        if self._cancel:
            self._cancel.set()
        self._generation += 1
        self.result, self.analyzed_config = None, None
        try:
            self.after_cancel(self._poll_id)
        except tk.TclError:
            pass
