"""Embedded, offline Fourier playground. No acquisition or controller side effects."""
from __future__ import annotations

import csv
import copy
import math
import time
import tkinter as tk
from tkinter import filedialog, ttk

from controllab.ui.parameter_slider import NumericInput, ParameterSlider, SliderRange

import numpy as np

from controllab.core.fourier_lab import (Component, alias_frequency, decompose, path_reconstruct,
    path_spectrum, preset_components, preset_path, reconstruct, reconstruct_band,
    reconstruct_selected, synthesize)
from controllab.ui.cached_notebook import CachedNotebook
from controllab.ui.fourier_principle import FourierPrinciple
from controllab.ui.fourier_synthesis_view import SynthesisAnimation
from controllab.ui.fourier_path_view import draw_path_view
from controllab.ui.fourier_filter import FourierFilter


class FourierLab(ttk.Frame):
    def __init__(self, parent, plot_class, scroll_class, colors, font, get_data, send_data, go_back, send_result=None):
        super().__init__(parent)
        self.colors, self.font = colors, font
        self.plot_class, self.scroll_class = plot_class, scroll_class
        self.get_data, self.send_data, self.go_back = get_data, send_data, go_back
        self.send_result = send_result
        self.source_kind = None
        self.source_record = None
        self.snapshot_identity = None
        self.analysis_applied = None
        self.manual_bins = []
        self.job = None
        self.playing = False
        self.active = False
        self.dead = False
        self.phase = 0.0
        self.components = preset_components("方波")
        self.synthetic = self.spectrum = self.path_spec = None
        self.stroke = None
        self.adjustments = []
        self.draw_mode = False
        self.message = tk.StringVar()
        self.play_text = tk.StringVar(value="播放")
        self.speed = tk.StringVar(value="0.25")
        self.timeline_value = tk.DoubleVar(value=0.)
        self.timeline_note = tk.StringVar()
        self.path_selected = tk.IntVar(value=0)
        self.path_show_target = tk.BooleanVar(value=True)
        bar = ttk.Frame(self)
        bar.pack(fill="x", pady=(0, 8))
        ttk.Button(bar, text="← 返回数据处理", command=go_back).pack(side="left")
        ttk.Label(bar, text="傅里叶实验", font=(font, 15, "bold")).pack(side="left", padx=14)
        ttk.Button(bar, text="恢复本实验默认", command=self.reset).pack(side="right")
        ttk.Button(bar, text="导出当前实验 CSV", command=self.export).pack(side="right", padx=6)
        self.source_banner = tk.StringVar(value="尚未读取记录")
        self.demo_banner = tk.StringVar()
        self.source_label = ttk.Label(self, textvariable=self.source_banner, wraplength=900,
                                      foreground=colors["blue"])
        self.source_label.pack(fill="x", pady=(0, 5))
        self.tabs = CachedNotebook(self)
        self.tabs.pack(fill="both", expand=True)
        self.panes = {}
        for key, label in (("analysis", "01 实际数据"), ("principle", "02 看懂分解"),
                           ("synthesis", "03 波形叠加"), ("filter", "04 滤波实验"), ("path", "附加：轮廓描边")):
            pane = ttk.Frame(self.tabs)
            self.tabs.add(pane, text=label)
            self.panes[key] = pane
        self._build_synthesis()
        self._build_path()
        self._build_analysis()
        self.principle = FourierPrinciple(self.panes["principle"], colors, font,
            lambda: self.load_analysis("recording"), self.known_frequency_example,
            self.apply_component_selection, self.pause_principle, seek=self.seek_principle)
        self.principle.pack(fill="both", expand=True)
        self.filter_panel = FourierFilter(self.panes["filter"], scroll_class, colors, font,
            self.get_filter_synthetic, self.get_data, self.filter_example, self.pause, self.seek_animation)
        self.filter_panel.pack(fill="both", expand=True)
        transport = ttk.Frame(self)
        transport.pack(side="bottom", fill="x", pady=(6, 0), before=self.tabs)
        self.timeline = ttk.Frame(transport)
        ttk.Button(self.timeline, text="回到起点", command=lambda: self.seek_animation(0.)).pack(side="left")
        self.time_scale = ttk.Scale(self.timeline, variable=self.timeline_value, from_=0., to=1.,
                                    command=self.seek_animation)
        self.time_scale.pack(side="left", fill="x", expand=True, padx=8)
        ttk.Label(self.timeline, textvariable=self.timeline_note, width=24).pack(side="right")
        transport_row = ttk.Frame(transport)
        transport_row.pack(fill="x")
        self.transport_controls = ttk.Frame(transport_row)
        self.transport_controls.pack(side="left")
        self.play_button = ttk.Button(self.transport_controls, textvariable=self.play_text, command=self.toggle_play)
        self.play_button.pack(side="left")
        ttk.Button(self.transport_controls, text="单步", command=self.step).pack(side="left", padx=5)
        ttk.Label(self.transport_controls, text="动画速度 / 进度每秒").pack(side="left", padx=(8, 4))
        ttk.Combobox(self.transport_controls, textvariable=self.speed, values=("0.1", "0.25", "0.5", "1"), width=6,
                     state="readonly").pack(side="left")
        self.message_label = ttk.Label(transport_row, textvariable=self.message, wraplength=360)
        self.message_label.pack(side="left", padx=14, fill="x", expand=True)
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed, add="+")
        self.bind("<Destroy>", self._destroyed, add="+")
        self.refresh_components()
        self.calculate_synthesis()
        self.apply_shape()
        # Acquisition/CSV data is the primary path. The synthetic exercises
        # require an explicit source choice and never masquerade as a device.
        self.tabs.select(self.panes["analysis"])
        self.recording_changed(live=False)

    def _columns(self, key):
        pane = self.panes[key]
        side = ttk.Frame(pane, width=280)
        side.pack(side="left", fill="y", padx=(0, 10), pady=8)
        side.pack_propagate(False)
        scroll = self.scroll_class(side)
        scroll.pack(fill="both", expand=True)
        scroll.inner.configure(padding=(10, 8))
        right = ttk.Frame(pane)
        right.pack(side="left", fill="both", expand=True, pady=8)
        return scroll.inner, right

    def _note(self, parent, text):
        ttk.Label(parent, text=text, wraplength=245, justify="left", foreground=self.colors["muted"]).pack(fill="x", pady=8)

    def _number(self, parent, label, default, limits):
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=3)
        ttk.Label(row, text=label).pack(side="left")
        var = tk.StringVar(value=default)
        NumericInput(row, var, limits, width=10).pack(side="right")
        return var

    def _adjustable(self, parent, label, default, increment, limits):
        ttk.Label(parent, text=label).pack(anchor="w", pady=(6, 2))
        row = ttk.Frame(parent)
        row.pack(fill="x")
        var, step = tk.StringVar(value=default), tk.StringVar(value=increment)
        self.adjustments.append((var, step, default, increment))
        def move(direction):
            try:
                value, delta = float(var.get()), float(step.get())
                if not math.isfinite(delta) or delta <= 0 or not math.isfinite(value):
                    raise ValueError("步进值须为有限正数。")
                var.set(f"{value+direction*delta:.10g}")
            except ValueError as exc:
                self.message.set(f"参数未修改：{exc}")
        ttk.Button(row, text="−", width=3, command=lambda: move(-1)).pack(side="left")
        ttk.Entry(row, textvariable=var, width=10).pack(side="left", fill="x", expand=True, padx=3)
        ttk.Button(row, text="+", width=3, command=lambda: move(1)).pack(side="left")
        ParameterSlider(parent, var, limits).pack(fill="x", pady=(2, 0))
        step_row = ttk.Frame(parent)
        step_row.pack(fill="x", pady=(2, 0))
        ttk.Label(step_row, text="每次增减").pack(side="left")
        ttk.Entry(step_row, textvariable=step, width=8).pack(side="right")
        return var

    def _build_synthesis(self):
        left, right = self._columns("synthesis")
        self._note(left, "选择预设或编辑分量：\nA·cos(2πft+φ)；φ = −90° 为正弦。送入处理后可保存为实验。")
        self.wave_name = tk.StringVar(value="方波")
        ttk.Combobox(left, textvariable=self.wave_name, values=("正弦", "方波", "三角波", "锯齿波"), state="readonly").pack(fill="x")
        ttk.Button(left, text="载入波形预设", command=self.apply_wave).pack(fill="x", pady=4)
        ttk.Button(left, text="入门：2 Hz + 7 Hz", command=self.known_frequency_example).pack(fill="x", pady=2)
        component_box = ttk.Frame(left)
        component_box.pack(fill="x", pady=5)
        self.component_list = ttk.Treeview(component_box, columns=("f", "a", "p"), show="headings", height=3, selectmode="browse")
        for key, text in (("f", "频率 Hz"), ("a", "幅值"), ("p", "相位 °")):
            self.component_list.heading(key, text=text)
            self.component_list.column(key, width=70, stretch=True)
        component_scroll = ttk.Scrollbar(component_box, orient="vertical", command=self.component_list.yview)
        component_scroll.pack(side="right", fill="y")
        self.component_list.configure(yscrollcommand=component_scroll.set)
        self.component_list.pack(side="left", fill="x", expand=True)
        self.component_list.bind("<<TreeviewSelect>>", self.select_component)
        self.freq = self._adjustable(left, "频率 / Hz", "1", "0.1", SliderRange(0, 1000, bend=.1))
        self.amp = self._adjustable(left, "幅值 A", "1", "0.1", SliderRange(-1000, 1000, bend=.1))
        self.angle = self._adjustable(left, "相位 / °", "-90", "5", SliderRange(-360, 360, 1))
        buttons = ttk.Frame(left)
        buttons.pack(fill="x", pady=8)
        for text, action in (("新增", "add"), ("修改", "edit"), ("删除", "remove")):
            ttk.Button(buttons, text=text, width=6, command=lambda a=action: self.edit_component(a)).pack(side="left", padx=2)
        self.fs = self._number(left, "采样率 / Hz", "100", SliderRange(2, 5000, 1, bend=25))
        self.duration = self._number(left, "时长 / s", "2", SliderRange(.1, 120, bend=.5))
        ttk.Button(left, text="更新叠加结果", command=self.calculate_synthesis, style="Accent.TButton").pack(fill="x", pady=6)
        ttk.Button(left, text="送入数据处理", command=self.send_synthetic).pack(fill="x", pady=3)
        ttk.Button(left, text="分解这个信号 →", command=lambda: self.load_analysis("synthetic", select=True)).pack(fill="x", pady=3)
        self.synthesis_info = tk.StringVar()
        ttk.Label(left, textvariable=self.synthesis_info, wraplength=245, foreground=self.colors["muted"]).pack(fill="x", pady=8)
        self.synthesis_display = CachedNotebook(right)
        self.synthesis_display.pack(fill="both", expand=True)
        animation, charts = ttk.Frame(self.synthesis_display), ttk.Frame(self.synthesis_display)
        self.synthesis_animation_pane = animation
        self.synthesis_display.add(animation, text="动画讲解：旋转 → 投影 → 相加")
        self.synthesis_display.add(charts, text="曲线与频谱")
        self.synthesis_animation = SynthesisAnimation(animation, self.colors, self.font, self.seek_animation)
        self.synthesis_animation.pack(fill="both", expand=True)
        self.sum_plot = self.plot_class(charts, "各分量与叠加结果（余弦约定）", "幅值", height=230, include_zero=False)
        self.sum_plot.pack(fill="both", expand=True, pady=(0, 7))
        self.synthesis_views = CachedNotebook(charts)
        self.synthesis_views.pack(fill="both", expand=True)
        spec, rotor = ttk.Frame(self.synthesis_views), ttk.Frame(self.synthesis_views)
        self.synthesis_views.add(spec, text="频谱")
        self.synthesis_views.add(rotor, text="旋转向量：实部就是输出")
        self.synth_plot = self.plot_class(spec, "采样后的单边幅度谱", "幅值", x_name="f", x_unit="Hz", height=180)
        self.synth_plot.pack(fill="both", expand=True)
        self.rotor = tk.Canvas(rotor, background=self.colors["card"], highlightthickness=0, height=180)
        self.rotor.pack(fill="both", expand=True)
        self.rotor.bind("<Configure>", lambda e: self.draw_rotor())

    def _build_path(self):
        left, right = self._columns("path")
        self._note(left, "圆的半径是系数大小，转速是整数频率，起始角度是相位。正负频率沿相反方向旋转，首尾相接的终点描出轮廓。")
        self.shape_name = tk.StringVar(value="心形")
        ttk.Combobox(left, textvariable=self.shape_name, values=("圆", "心形", "星形", "方形"), state="readonly").pack(fill="x")
        ttk.Button(left, text="载入轮廓", command=self.apply_shape).pack(fill="x", pady=5)
        ttk.Button(left, text="手绘轮廓", command=self.enable_drawing).pack(fill="x", pady=5)
        self._note(left, "点击手绘后，在右侧按住左键画一笔；松开后自动连接首尾。建议画闭合线条。")
        self.circle_count = self._number(left, "旋转圆数 / 0～64", "16", SliderRange(0, 64, 1))
        ttk.Button(left, text="更新旋转圆", command=self.update_path, style="Accent.TButton").pack(fill="x", pady=7)
        shortcuts = ttk.Frame(left)
        shortcuts.pack(fill="x", pady=3)
        for count in (1, 4, 16, 64):
            ttk.Button(shortcuts, text=f"{count}圆", width=4,
                       command=lambda n=count: self.set_path_count(n)).pack(side="left", padx=1)
        ttk.Checkbutton(left, text="显示目标轮廓（灰虚线）", variable=self.path_show_target,
                        command=self.draw_path).pack(fill="x", pady=6)
        choose = ttk.Frame(left)
        choose.pack(fill="x", pady=3)
        ttk.Button(choose, text="← 前一个圆", command=lambda: self.select_path_circle(self.path_selected.get()-1)).pack(side="left")
        ttk.Button(choose, text="后一个圆 →", command=lambda: self.select_path_circle(self.path_selected.get()+1)).pack(side="right")
        self.path_info = tk.StringVar()
        ttk.Label(left, textvariable=self.path_info, wraplength=245, foreground=self.colors["muted"]).pack(fill="x", pady=8)
        self.path_canvas = tk.Canvas(right, background=self.colors["card"], highlightthickness=1,
                                     highlightbackground=self.colors["line"])
        self.path_canvas.pack(fill="both", expand=True)
        self.path_canvas.bind("<Configure>", lambda e: self.draw_path())
        self.path_canvas.bind("<ButtonPress-1>", self.stroke_start)
        self.path_canvas.bind("<B1-Motion>", self.stroke_move)
        self.path_canvas.bind("<ButtonRelease-1>", self.stroke_end)

    def _build_analysis(self):
        left, right = self._columns("analysis")
        self._note(left, "1 读取记录 → 2 设置频段 → 3 对比结果 → 4 送回数据处理。采集页手动送入第 2 步时会自动更新这里。")
        ttk.Button(left, text="读取当前原始记录", command=lambda: self.load_analysis("recording"), style="Accent.TButton").pack(fill="x", pady=4)
        self.analysis_method = tk.StringVar(value="按频段保留（离线）")
        ttk.Label(left, text="处理方式").pack(anchor="w", pady=(7, 2))
        ttk.Combobox(left, textvariable=self.analysis_method, state="readonly",
                     values=("按频段保留（离线）", "按幅值保留 N 项", "原理页自选频率")).pack(fill="x")
        controls = ttk.Frame(left)
        controls.pack(fill="x")
        self.band_controls, self.count_controls = ttk.Frame(controls), ttk.Frame(controls)
        self.band_low = self._number(self.band_controls, "频段下限 / Hz", "0", SliderRange(0, 10000, bend=1))
        self.band_high = self._number(self.band_controls, "频段上限 / Hz", "25", SliderRange(0, 10000, bend=1))
        self.keep = self._number(self.count_controls, "保留非直流频率数", "3", SliderRange(0, 75000, 1, bend=10))
        self.analysis_method.trace_add("write", lambda *_: self._analysis_mode_changed())
        self._analysis_mode_changed()
        self.remove_mean = tk.BooleanVar(value=False)
        ttk.Checkbutton(left, text="去除均值（查看零偏后的波动）", variable=self.remove_mean).pack(anchor="w", pady=5)
        ttk.Button(left, text="更新重建", command=self.update_analysis, style="Accent.TButton").pack(fill="x", pady=6)
        ttk.Button(left, text="保留全部频率", command=self.keep_all).pack(fill="x", pady=4)
        actions = ttk.Frame(right)
        actions.grid(row=0, column=0, sticky="ew", pady=(0, 4))
        self.apply_result_button = ttk.Button(actions, text="将结果送回数据处理 →", command=self.send_reconstructed,
                                             state="normal" if self.send_result else "disabled")
        self.apply_result_button.pack(side="right")
        ttk.Button(actions, text="恢复输入快照", command=self.restore_source,
                   state="normal" if self.send_result else "disabled").pack(side="left")
        ttk.Button(actions, text="看这段数据怎么分解 →", command=self.show_principle).pack(side="left", padx=6)
        ttk.Button(left, text="切换至合成示例", command=lambda: self.load_analysis("synthetic")).pack(fill="x", pady=4)
        self.analysis_info = tk.StringVar()
        ttk.Label(left, textvariable=self.analysis_info, wraplength=245, foreground=self.colors["muted"]).pack(fill="x", pady=8)
        self.bin_list = ttk.Treeview(left, columns=("f", "a", "p"), show="headings", height=7)
        for key, title in (("f", "频率 Hz"), ("a", "幅值"), ("p", "相位 °")):
            self.bin_list.heading(key, text=title)
            self.bin_list.column(key, width=75, stretch=True)
        self.bin_list.pack(fill="x")
        self.bin_list.bind("<<TreeviewSelect>>", self.select_bin)
        self._note(left, "按频段是整段离线频域截断，会有端点振铃，不等同于设备上的实时低通。直流由去均值选项独立决定。\n\n频率表列最强的 12 项；点击可查看单项波形。非整周期有频谱泄漏，接近零的幅值没有可靠相位。")
        self.analysis_state = tk.StringVar()
        ttk.Label(right, textvariable=self.analysis_state, wraplength=550, foreground=self.colors["muted"]).grid(row=1, column=0, sticky="ew", pady=(0, 5))
        self.reconstruction_plot = self.plot_class(right, "原始采样与频率重建", "幅值", height=250, include_zero=False)
        self.reconstruction_plot.grid(row=2, column=0, sticky="nsew", pady=(0, 8))
        self.analysis_plot = self.plot_class(right, "全频谱与保留频谱（单边）", "幅值", x_name="f", x_unit="Hz", height=200)
        self.analysis_plot.grid(row=3, column=0, sticky="nsew")
        right.columnconfigure(0, weight=1)
        right.rowconfigure(2, weight=1, minsize=135)
        right.rowconfigure(3, weight=1, minsize=135)

    def _analysis_mode_changed(self):
        self.band_controls.pack_forget()
        self.count_controls.pack_forget()
        if self.analysis_method.get() == "按频段保留（离线）":
            self.band_controls.pack(fill="x")
        elif self.analysis_method.get() == "按幅值保留 N 项":
            self.count_controls.pack(fill="x")

    def show_principle(self):
        self.tabs.select(self.panes["principle"])

    def pause_principle(self):
        self.pause()
        self.phase = 0

    def seek_principle(self, progress):
        self.pause()
        self.phase = max(0., min(1., float(progress)))
        self.principle.set_progress(self.phase)

    def known_frequency_example(self):
        self.components = [Component(0, .2), Component(2, 1, -90), Component(7, .35, 30)]
        self.fs.set("100")
        self.duration.set("2")
        self.refresh_components()
        self.calculate_synthesis()
        self.load_analysis("synthetic")

    def get_filter_synthetic(self):
        if self.synthetic is None:
            return None
        t, y = self.synthetic
        return {"t": t.copy(), "signal": y.copy(), "name": "波形叠加实验（已应用参数）"}

    def filter_example(self):
        self.known_frequency_example()
        self.filter_panel.load_source("synthetic")
        self.tabs.select(self.panes["filter"])

    def apply_component_selection(self, indices, remove_mean):
        if self.spectrum is None:
            return
        # Validate before replacing the current applied selection.
        reconstruct_selected(self.spectrum, indices, keep_mean=not remove_mean)
        self.manual_bins = list(indices)
        self.remove_mean.set(bool(remove_mean))
        self.analysis_method.set("原理页自选频率")
        self.update_analysis()
        self.tabs.select(self.panes["analysis"])

    def guard(self, action):
        try:
            action()
            return True
        except (ValueError, TypeError, OverflowError) as exc:
            self.message.set(f"未应用：{exc}")
            return False

    def refresh_components(self):
        self.component_list.delete(*self.component_list.get_children())
        for i, c in enumerate(self.components):
            tag = f"component_{i}"
            self.component_list.tag_configure(tag, foreground=self.synthesis_animation.color(i))
            self.component_list.insert("", "end", iid=str(i), tags=(tag,),
                                       values=(f"{c.frequency:g}", f"{c.amplitude:.5g}", f"{c.phase:g}"))

    def select_component(self, event=None):
        selection = self.component_list.selection()
        if selection and int(selection[0]) < len(self.components):
            c = self.components[int(selection[0])]
            self.synthesis_animation.selected.set(str(int(selection[0])+1))
            self.synthesis_animation.draw()
            for var, value in ((self.freq, c.frequency), (self.amp, c.amplitude), (self.angle, c.phase)):
                var.set(f"{value:.10g}")

    def edit_component(self, action):
        def apply():
            candidate = list(self.components)
            selection = self.component_list.selection()
            if action != "add" and not selection:
                raise ValueError("请先选择一个分量。")
            if action == "remove":
                del candidate[int(selection[0])]
            else:
                c = Component(float(self.freq.get()), float(self.amp.get()), float(self.angle.get()))
                if action == "add":
                    candidate.append(c)
                else:
                    candidate[int(selection[0])] = c
            synthesize(candidate, float(self.fs.get()), float(self.duration.get()))
            self.components = candidate
            self.refresh_components()
            self.calculate_synthesis()
        self.guard(apply)

    def apply_wave(self):
        self.components = preset_components(self.wave_name.get())
        self.refresh_components()
        self.calculate_synthesis()

    def calculate_synthesis(self):
        def apply():
            fs, duration = float(self.fs.get()), float(self.duration.get())
            t, y, waves = synthesize(self.components, fs, duration)
            spectrum = decompose(t, y)
            # Dense curve is only a visual reference, not extra acquired samples.
            dense_count = min(12000, max(len(t), int(duration*max(c.frequency for c in self.components)*24)+1))
            dense_t = np.linspace(0, t[-1], dense_count)
            dense_y = sum(c.amplitude*np.cos(2*np.pi*c.frequency*dense_t+np.deg2rad(c.phase)) for c in self.components)
            palette = [self.colors[k] for k in ("green", "purple", "raw", "orange")]
            lines = [(f"分量 {i+1}", palette[i % len(palette)], t, wave, True) for i, wave in enumerate(waves[:8])]
            lines += [("连续参考", self.colors["raw"], dense_t, dense_y, True),
                      ("采样叠加", self.colors["blue"], t, y, False)]
            self.sum_plot.set_data(lines)
            self.synth_plot.set_data([("采样频谱", self.colors["blue"], spectrum["frequency"], spectrum["amplitude"], False)])
            self.synthetic = (t, y)
            self.synth_components = tuple(self.components)
            self.synth_duration = duration
            self.synthesis_animation.set_data(self.synth_components, duration)
            aliases = [f"{c.frequency:g} → {alias_frequency(c.frequency, fs):g} Hz" for c in self.components if c.frequency >= fs/2]
            warning = "\n采样边界／混叠："+"；".join(aliases[:5])+"。负号表示反向旋转。" if aliases else "\n所有设定频率均低于采样率一半。"
            self.synthesis_info.set(f"{len(t)} 点 · Δf={spectrum['resolution']:.4g} Hz\n频谱来自采样点；灰虚线是连续参考。仅前 8 个分量单独绘线，其余仍参与求和。"+warning)
            self.pause()
            self.phase = 0
            self.draw_rotor()
            self.update_timeline()
            self.filter_panel.synthetic_changed()
            if self.source_kind == "synthetic":
                self.load_analysis("synthetic")
                self.message.set("叠加与原理联动已同步更新；切到看懂分解观察幅值和相位怎样改变。")
            else:
                self.message.set("叠加已更新；点“分解这个信号”可带入原理联动，当前实际记录保持原样。")
        return self.guard(apply)

    def send_synthetic(self):
        if self.calculate_synthesis():
            t, y = self.synthetic
            self.send_data(t.copy(), y.copy())
            self.go_back()

    def load_analysis(self, source, select=False):
        def apply():
            if source == "synthetic":
                t, y = self.synthetic
                name = "波形叠加实验（已应用参数）"
                data = {"t": t.tolist(), "signal": y.tolist(), "name": name,
                        "truth": None, "u": None, "r": None}
                target = None
            else:
                data = self.get_data()
                if not data:
                    raise ValueError("请先在数据处理页导入或接收数据。")
                t, y, name = data["t"], data["signal"], data.get("name", "记录")
                target = data
            candidate = decompose(t, y)
            self.spectrum, self.analysis_name = candidate, name
            self.manual_bins = []
            self.source_kind, self.source_record = source, copy.deepcopy(data)
            self.snapshot_identity = target
            self.analysis_method.set("按频段保留（离线）" if source == "recording" else "按幅值保留 N 项")
            self.band_low.set("0")
            self.band_high.set(format(candidate["sample_rate"]/2, ".15g"))
            self.keep.set(str(min(3, len(candidate["order"]))))
            self.remove_mean.set(False)
            self.source_banner.set(f"分解来源：{name}  ·  {len(y):,} 点  ·  {candidate['sample_rate']:.6g} Hz  ·  已读取快照")
            self.apply_result_button.configure(state="normal" if self.send_result else "disabled")
            self.update_analysis()
            self.principle.set_spectrum(candidate)
            if select:
                self.tabs.select(self.panes["analysis"])
        return self.guard(apply)

    def recording_changed(self, live=False):
        data = self.get_data()
        if data is None:
            self.source_banner.set("尚无记录，请先采集或导入 CSV，再读取当前原始记录。")
            self.apply_result_button.configure(state="disabled")
            return
        if data is self.snapshot_identity:
            return
        if live:
            # Keep a stable analysis window while acquisition continues. This
            # banner prevents a snapshot from looking like live current data.
            self.source_banner.set(f"有新采集数据：{data.get('name', '记录')} · {len(data['t']):,} 点；点击“读取当前原始记录”刷新。下图仍为上次快照。")
            return
        self.pause()
        if not self.load_analysis("recording", select=True):
            self.spectrum = self.source_record = self.analysis_applied = None
            self.principle.set_spectrum(None)
            self.source_kind = None
            self.reconstruction_plot.set_data([])
            self.analysis_plot.set_data([])
            self.bin_list.delete(*self.bin_list.get_children())
            self.analysis_info.set("新记录尚未分解。"+self.message.get())
            self.analysis_state.set(self.message.get())
            self.source_banner.set(f"新记录：{data.get('name', '记录')} · 未应用；下方已清除旧图，请检查时间戳。")
            self.apply_result_button.configure(state="disabled")

    def update_analysis(self):
        def apply():
            if self.spectrum is None:
                raise ValueError("请先载入信号。")
            s = self.spectrum
            keep_mean = not self.remove_mean.get()
            method = self.analysis_method.get()
            if method == "按频段保留（离线）":
                low, high = float(self.band_low.get()), float(self.band_high.get())
                y, mask = reconstruct_band(s, low, high, keep_mean=keep_mean)
                description = f"频段 {low:g}～{high:g} Hz"
                parameters = {"mode": "band", "low": low, "high": high, "remove_mean": not keep_mean}
            elif method == "按幅值保留 N 项":
                count = int(self.keep.get())
                y, mask = reconstruct(s, count, keep_mean=keep_mean)
                description = f"按幅值保留 {count} 项"
                parameters = {"mode": "largest", "count": count, "remove_mean": not keep_mean}
            else:
                y, mask = reconstruct_selected(s, self.manual_bins, keep_mean=keep_mean)
                description = ("自选 " + "、".join(f"{s['frequency'][k]:.4g}" for k in self.manual_bins[:6])+" Hz"
                               if self.manual_bins else "仅保留均值" if keep_mean else "未选频率（零输出）")
                parameters = {"mode": "selected", "bins": list(self.manual_bins), "remove_mean": not keep_mean}
            count = int(np.count_nonzero(mask[1:]))
            self.reconstructed, self.retained = y, mask
            self.analysis_applied = parameters
            self.reconstruction_plot.set_data([("重建", self.colors["blue"], s["t"], y, False),
                                               ("原始", self.colors["orange"], s["t"], s["signal"], True)])
            self.analysis_plot.set_data([("保留", self.colors["blue"], s["frequency"], np.where(mask, s["amplitude"], 0), False),
                                        ("全部", self.colors["orange"], s["frequency"], s["amplitude"], True)])
            rms = float(np.sqrt(np.mean((y-s["signal"])**2)))
            constant = bool(np.all(s["signal"] == s["signal"][0]))
            detail = ("整段读数相同：仅有直流；去均值后应为零。此记录不能用于估计运动频率或漂移。" if constant
                      else "按频段截断为离线处理，可能有端点振铃；残差小不等于去噪准确。")
            if not keep_mean:
                detail += " 去均值改变输出原点，输入 u 和目标 r 不自动修改；用于辨识前需核对工作点。"
            self.analysis_info.set(f"来源：{self.analysis_name}\n{len(y)} 点 · {s['sample_rate']:.6g} Hz\n频率间隔 {s['resolution']:.6g} Hz\n原始均值：{s['coeff'][0].real:.6g}\n{description} · {'已去均值' if not keep_mean else '保留均值'}\n保留 {count}/{len(s['order'])} 个非直流频率\n残差 RMS：{rms:.6g}\n{detail}")
            brief = "\n整段读数相同，仅有直流；去均值后为零。" if constant else ""
            self.analysis_state.set(f"{description} · {'去均值' if not keep_mean else '保留均值'} · RMS（对原始）{rms:.5g}"+brief)
            self.bin_list.delete(*self.bin_list.get_children())
            for k in s["order"][:12]:
                self.bin_list.insert("", "end", iid=str(k), values=(f"{s['frequency'][k]:.5g}", f"{s['amplitude'][k]:.5g}", f"{s['phase'][k]:.4g}"))
            self.message.set("结果已更新；右上可送回数据处理。读取的是原始记录，不是数据处理页的“处理后”曲线。")
        return self.guard(apply)

    def select_bin(self, event=None):
        selected = self.bin_list.selection()
        if not selected or self.spectrum is None:
            return
        s, k = self.spectrum, int(selected[0])
        self.principle.choose(k)
        wave = s["amplitude"][k]*np.cos(2*np.pi*s["frequency"][k]*s["t"]+np.deg2rad(s["phase"][k]))
        self.reconstruction_plot.set_data([
            ("重建", self.colors["blue"], s["t"], self.reconstructed, False),
            ("原始", self.colors["orange"], s["t"], s["signal"], True),
            (f"选中 {s['frequency'][k]:.4g} Hz", self.colors["purple"], s["t"], wave, False)])
        self.message.set(f"紫线为选中频率的单独贡献：A={s['amplitude'][k]:.5g}，φ={s['phase'][k]:.4g}°。点击更新重建可清除此线。")

    def keep_all(self):
        if self.spectrum is not None:
            self.analysis_method.set("按频段保留（离线）")
            self.band_low.set("0")
            self.band_high.set(format(self.spectrum["sample_rate"]/2, ".15g"))
            self.remove_mean.set(False)
            self.keep.set(str(len(self.spectrum["order"])))
            self.update_analysis()

    def send_reconstructed(self):
        if self.send_result is None or not self.update_analysis():
            return False
        data = copy.deepcopy(self.source_record)
        data["t"] = self.spectrum["t"].tolist()
        data["signal"] = self.reconstructed.tolist()
        p = self.analysis_applied
        if p["mode"] == "band":
            method = f"{p['low']:g}～{p['high']:g} Hz"
        elif p["mode"] == "largest":
            method = f"保留 {p['count']} 项"
        else:
            method = ("自选 " + "、".join(f"{self.spectrum['frequency'][k]:.5g}" for k in p["bins"])+" Hz"
                      if p["bins"] else "仅均值" if not p["remove_mean"] else "零输出")
        data["name"] = f"{self.analysis_name} / 傅里叶离线 {method}"+ (" / 去均值" if p["remove_mean"] else "")
        data["fourier_processing"] = dict(p)
        if p["remove_mean"]:
            data["truth"] = None  # changed output origin; do not claim absolute accuracy
        try:
            self.send_result(data)
        except (ValueError, TypeError, OverflowError) as exc:
            self.message.set(f"结果未送回：{exc}")
            return False
        self.go_back()
        return True

    def restore_source(self):
        if self.source_record is None or self.send_result is None:
            return False
        data = copy.deepcopy(self.source_record)
        data["fourier_processing"] = None
        self.send_result(data)
        self.go_back()
        return True

    def apply_shape(self):
        def apply():
            candidate = path_spectrum(preset_path(self.shape_name.get()))
            self.path_spec = candidate
            self.draw_mode = False
            self.path_canvas.configure(cursor="")
            self.update_path()
        self.guard(apply)

    def update_path(self):
        def apply():
            count = int(self.circle_count.get())
            if not 0 <= count <= 64:
                raise ValueError("旋转圆数须为 0～64 的整数。")
            phase = np.arange(513)/512
            rebuilt = path_reconstruct(self.path_spec, count, phase)
            self.path_count, self.path_curve = count, rebuilt
            self.path_selected.set(min(self.path_selected.get(), max(0, count-1)))
            self.pause()
            self.phase = 0
            rms = np.sqrt(np.mean(abs(rebuilt[:-1]-self.path_spec["points"])**2))
            self.path_info.set(f"512 个等弧长采样点\n{count} 个旋转圆 + 直流位置\n坐标重建 RMS：{rms:.4g}\n\n圆越多通常越接近轮廓。尖角附近可能出现振铃；轨迹闭合后会循环播放。\n\n此处对 x+iy 做复数变换，系数不作单边频谱的翻倍处理。")
            self.draw_path()
            self.update_timeline()
            self.message.set("轮廓已更新；点击播放观察圆链终点描边。")
        return self.guard(apply)

    def set_path_count(self, count):
        self.circle_count.set(str(count))
        self.update_path()

    def select_path_circle(self, index):
        if hasattr(self, "path_count") and self.path_count:
            self.path_selected.set(index % self.path_count)
            self.draw_path()

    def seek_animation(self, progress):
        self.pause()
        self.phase = max(0., min(1., float(progress)))
        self.animate_frame()

    def update_timeline(self):
        self.timeline_value.set(self.phase)
        if self.current_tab() == "synthesis" and hasattr(self, "synth_duration"):
            self.timeline_note.set(f"t = {self.phase*self.synth_duration:.3f} s · {self.phase*100:.1f}%")
        elif self.current_tab() == "filter" and self.filter_panel.result is not None:
            t = self.filter_panel.result.t
            self.timeline_note.set(f"t = {t[min(len(t)-1, int(self.phase*(len(t)-1)))]:.3f} s · {self.phase*100:.1f}%")
        else:
            self.timeline_note.set(f"轮廓进度 {self.phase*100:.1f}%")

    def enable_drawing(self):
        self.pause()
        self.draw_mode = True
        self.path_canvas.configure(cursor="crosshair")
        self.message.set("在画布按住左键画一笔，松开后应用。端点将自动相连。")

    def stroke_start(self, event):
        if self.draw_mode:
            self.stroke = [(event.x, event.y)]
            self.path_canvas.delete("all")

    def stroke_move(self, event):
        if self.draw_mode and self.stroke is not None and len(self.stroke) < 20000:
            old = self.stroke[-1]
            self.stroke.append((event.x, event.y))
            self.path_canvas.create_line(*old, event.x, event.y, fill=self.colors["blue"], width=2)

    def stroke_end(self, event):
        if not self.draw_mode or self.stroke is None:
            return
        def apply():
            z = np.array([complex(x, -y) for x, y in self.stroke])
            z -= np.mean(z)
            scale = max(np.max(abs(z)), 1)
            candidate = path_spectrum(z/scale)
            self.path_spec = candidate
            self.draw_mode = False
            self.path_canvas.configure(cursor="")
            self.update_path()
        self.guard(apply)
        self.stroke = None

    def _canvas_line(self, canvas, points, center, scale, **kwargs):
        xy = np.column_stack((center[0]+np.real(points)*scale, center[1]-np.imag(points)*scale)).ravel().tolist()
        if len(xy) >= 4:
            canvas.create_line(*xy, **kwargs)

    def draw_path(self):
        if self.path_spec is None or self.draw_mode or not hasattr(self, "path_curve"):
            return
        draw_path_view(self)

    def draw_rotor(self):
        if self.synthetic is None:
            return
        self.synthesis_animation.set_progress(self.phase)
        if self.synthesis_display.select() == str(self.synthesis_animation_pane):
            return
        canvas = self.rotor
        w, h = canvas.winfo_width(), canvas.winfo_height()
        if w < 20 or h < 20:
            return
        canvas.delete("all")
        seconds = self.phase*self.synth_duration
        vectors = np.array([c.amplitude*np.exp(1j*(2*np.pi*c.frequency*seconds+np.deg2rad(c.phase))) for c in self.synth_components])
        chain = np.r_[0j, np.cumsum(vectors)]
        radius = max(sum(c.amplitude for c in self.synth_components), 1e-6)
        scale, center = min(w*.38, h*.36)/radius, (w*.43, h*.50)
        canvas.create_line(center[0]-radius*scale, center[1], center[0]+radius*scale, center[1], fill=self.colors["line"])
        for start, v in zip(chain[:-1], vectors):
            x, y, r = center[0]+start.real*scale, center[1]-start.imag*scale, abs(v)*scale
            canvas.create_oval(x-r, y-r, x+r, y+r, outline=self.colors["line"])
        self._canvas_line(canvas, chain, center, scale, fill=self.colors["blue"], width=2)
        x, y = center[0]+chain[-1].real*scale, center[1]-chain[-1].imag*scale
        canvas.create_line(x, y, x, center[1], fill=self.colors["orange"], dash=(4, 3))
        canvas.create_oval(x-4, center[1]-4, x+4, center[1]+4, fill=self.colors["accent"], outline=self.colors["ink"])
        canvas.create_text(12, 10, anchor="nw", text=f"t = {seconds:.3f} s · 实部（输出） = {chain[-1].real:.5g}", fill=self.colors["ink"])
        plot = self.sum_plot
        plot.delete("fourier_playhead")
        left, top, right, bottom, lo, hi, xmax = plot.geometry_data()
        xmin, xmax = plot.visible_x_range()
        if xmin <= seconds <= xmax:
            px = left+(seconds-xmin)/(xmax-xmin)*(right-left)
            py = bottom-(chain[-1].real-lo)/(hi-lo)*(bottom-top)
            plot.create_line(px, top, px, bottom, fill=self.colors["orange"], dash=(4, 3), tags="fourier_playhead")
            if lo <= chain[-1].real <= hi:
                plot.create_oval(px-4, py-4, px+4, py+4, fill=self.colors["accent"], outline=self.colors["ink"], tags="fourier_playhead")

    def current_tab(self):
        return next((key for key, pane in self.panes.items() if self.tabs.select() == str(pane)), "synthesis")

    def _tab_changed(self, event=None):
        self.pause()
        mode = self.current_tab()
        self.filter_panel.set_active(self.active and mode == "filter")
        if mode in ("synthesis", "path", "filter"):
            self.timeline.pack(fill="x", pady=(0, 5), before=self.transport_controls.master)
            self.demo_banner.set("教学合成信号：可自定义频率、振幅和相位；动画为连续参考。" if mode == "synthesis"
                                 else "旋转圆绘图：对二维轮廓 x + iy 分解；黄色笔尖画出各向量相加的轨迹。")
            self.source_label.configure(textvariable=self.demo_banner)
            if mode == "filter":
                self.source_label.configure(textvariable=self.filter_panel.source_note)
        else:
            self.timeline.pack_forget()
            self.source_label.configure(textvariable=self.source_banner)
        self.update_timeline()
        self.animate_frame()
        self.play_button.configure(state="disabled" if mode == "analysis" else "normal")
        if mode == "analysis":
            self.transport_controls.pack_forget()
            self.message_label.configure(wraplength=880)
        else:
            self.transport_controls.pack(side="left", before=self.message_label)
            self.message_label.configure(wraplength=360)
        self.message.set({"synthesis": "点击播放或拖动时间：同色分量在同一时刻相加，圆链末端与输出点等高。",
                          "path": "点击播放或拖动进度；选择一个圆看它的半径、频率与相位。",
                          "filter": "在频谱放置或拖动截止/中心频率；播放和时间线可核对输入与实际滤波输出。",
                          "principle": "① 选频率 → ② 输入乘参考波并求平均 → ③ 逐项叠加还原。拖动时间线，核对同一个采样点。",
                          "analysis": "载入信号，改变保留频率数；点击频率表可查看单个分量。"}[mode])

    def toggle_play(self):
        if self.current_tab() == "filter" and self.filter_panel.result is None:
            self.message.set("先读取有效叠加信号或实际记录，再播放滤波对照。")
            return
        if self.current_tab() == "principle" and self.principle.spectrum is None:
            self.message.set("先读取有效记录或选择已知频率对照，再播放。")
            return
        if self.playing:
            self.pause()
        elif (self.active and self.current_tab() != "analysis"
              and not (self.current_tab() == "path" and self.draw_mode)):
            self.playing = True
            self.play_text.set("暂停")
            self.last_tick = time.monotonic()
            self.job = self.after(33, self.tick)

    def tick(self):
        self.job = None
        if not self.playing or not self.active or self.dead:
            return
        now = time.monotonic()
        delta = min(.15, now-self.last_tick)*float(self.speed.get())
        if self.current_tab() == "principle":
            self.phase = min(1., (0. if self.phase >= 1 else self.phase)+delta)
        else:
            self.phase = (self.phase+delta) % 1
        self.last_tick = now
        self.animate_frame()
        # Include painting in the frame budget instead of adding its duration
        # to every 33 ms interval, which makes a detailed canvas visibly slower.
        self.job = self.after(max(1, 33-int((time.monotonic()-now)*1000)), self.tick)

    def step(self):
        self.pause()
        if self.current_tab() == "analysis" or (self.current_tab() == "path" and self.draw_mode):
            return
        if self.current_tab() == "principle":
            if self.principle.spectrum is None:
                return
            self.phase = min(1., (0. if self.phase >= 1 else self.phase)+.01)
        else:
            self.phase = (self.phase+.01) % 1
        self.animate_frame()

    def animate_frame(self):
        self.update_timeline()
        mode = self.current_tab()
        if mode == "path":
            self.draw_path()
        elif mode == "principle":
            self.principle.set_progress(self.phase)
        elif mode == "filter":
            self.filter_panel.set_progress(self.phase)
        else:
            self.draw_rotor()

    def pause(self):
        self.playing = False
        self.play_text.set("播放")
        if self.job is not None:
            self.after_cancel(self.job)
            self.job = None

    def set_active(self, active):
        self.active = active
        self.filter_panel.set_active(active and self.current_tab() == "filter")
        if not active:
            self.pause()

    def reset(self):
        self.pause()
        for var, step, default, increment in self.adjustments:
            var.set(default)
            step.set(increment)
        self.wave_name.set("方波")
        self.fs.set("100")
        self.duration.set("2")
        self.shape_name.set("心形")
        self.circle_count.set("16")
        self.path_selected.set(0)
        self.path_show_target.set(True)
        self.synthesis_animation.selected.set("1")
        self.synthesis_animation.reference.set(True)
        self.speed.set("0.25")
        self.apply_wave()
        self.apply_shape()
        self.filter_panel.reset()
        self.load_analysis("recording")
        self.message.set("傅里叶实验已恢复默认；数据处理中的记录保持原样。")

    def export(self):
        if self.current_tab() in ("analysis", "principle") and self.spectrum is None:
            self.message.set("没有可导出的分解记录，请先读取数据。")
            return
        if self.current_tab() == "filter":
            try:
                self.filter_panel.export_rows()
            except ValueError as exc:
                self.message.set(str(exc))
                return
        path = filedialog.asksaveasfilename(parent=self, title="导出当前傅里叶实验", defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as stream:
                writer = csv.writer(stream)
                mode = self.current_tab()
                if mode == "path":
                    writer.writerow(("phase", "target_x", "target_y", "reconstructed_x", "reconstructed_y"))
                    for i, (a, b) in enumerate(zip(self.path_spec["points"], self.path_curve[:-1])):
                        writer.writerow((i/512, a.real, a.imag, b.real, b.imag))
                elif mode == "principle":
                    writer.writerow(("t", "y", "displayed_y", "selected_component", "reconstructed"))
                    writer.writerows(zip(self.spectrum["t"], self.spectrum["signal"], self.principle.display_signal,
                                         self.principle.probe["wave"], self.principle.reconstructed))
                elif mode == "analysis":
                    writer.writerow(("t", "y", "reconstructed"))
                    writer.writerows(zip(self.spectrum["t"], self.spectrum["signal"], self.reconstructed))
                elif mode == "filter":
                    writer.writerow(("t", "input", "filtered"))
                    writer.writerows(self.filter_panel.export_rows())
                else:
                    writer.writerow(("t", "y"))
                    writer.writerows(zip(*self.synthetic))
            self.message.set("当前已应用结果已导出为 CSV。参数修改后请先点击更新。")
        except OSError as exc:
            self.message.set(f"导出失败：{exc}")

    def shutdown(self):
        self.pause()
        self.principle.shutdown()
        self.filter_panel.shutdown()
        self.dead = True

    def _destroyed(self, event):
        if event.widget is self:
            self.shutdown()
