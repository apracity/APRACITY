"""One record, one frequency: winding, projection and additive reconstruction."""
from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk

from controllab.ui.parameter_slider import ParameterSlider, SliderRange

import numpy as np

from controllab.core.fourier_lab import frequency_probe, projection_frame, ranked_reconstruction, reconstruct_selected
from controllab.ui.fourier_decomposition import draw_decomposition, draw_decomposition_cursor
from controllab.ui.plot_widget import Plot


class FourierPrinciple(ttk.Frame):
    def __init__(self, parent, colors, font, read_current, known_example, apply_selection, pause, seek=None):
        super().__init__(parent)
        self.colors, self.font = colors, font
        self.apply_selection, self.pause = apply_selection, pause
        self.seek = seek
        self.spectrum = self.probe = None
        self.selected = set()
        self.progress = 0.0
        self.pending = None
        self.dead = False
        self.index = 0
        self.regions = {}
        self.view = tk.StringVar(value="逐项分解")
        self.stage = tk.IntVar(value=1)
        self.count = tk.StringVar(value="0")
        self.ranked_order = np.array([], dtype=int)
        self.energy = np.array([])
        self.reference = tk.BooleanVar(value=False)
        self.time_value = tk.DoubleVar(value=0.)
        self.time_note = tk.StringVar(value="拖动时间，观察端点怎样投影成波形点")
        self.mapping_state = None
        self.frequency = tk.StringVar(value="0")
        self.remove_mean = tk.BooleanVar(value=False)
        self.caption = tk.StringVar(value="读取一段记录，再试着对准它的频率。")
        ttk.Style(self).configure("Fourier.TButton", padding=(7, 4))
        first = ttk.Frame(self)
        first.pack(fill="x", pady=(5, 3))
        self.button(first, text="读取当前记录", width=12, command=read_current).pack(side="left", padx=(0, 5))
        ttk.Combobox(first, textvariable=self.view, values=("逐项分解", "映射投影", "分解全貌"),
                     state="readonly", width=10).pack(side="left", padx=(0, 7))
        self.view.trace_add("write", lambda *_: self.view_changed())
        self.steps = ttk.Frame(first)
        self.steps.pack(side="left", fill="x", expand=True)
        for number, title in ((1, "① 原始与频谱"), (2, "② 提取分量"), (3, "③ 叠加还原")):
            ttk.Radiobutton(self.steps, text=title, variable=self.stage, value=number,
                            command=self.stage_changed, style="Toolbutton").pack(side="left", padx=(0, 6))
        self.button(self.steps, text="下一步 →", command=self.next_stage).pack(side="right")
        self.actions = ttk.Frame(self)
        self.actions.pack(fill="x", pady=2)
        ttk.Checkbutton(self.actions, text="先减均值", variable=self.remove_mean,
                        command=self.mean_changed).pack(side="right", padx=4)
        self.probe_controls = ttk.Frame(self.actions)
        ttk.Label(self.probe_controls, text="探测 Hz").pack(side="left", padx=(0, 4))
        self.frequency_box = ttk.Spinbox(self.probe_controls, textvariable=self.frequency, from_=0, to=1e6,
                                         increment=.5, width=8, command=self.probe_entered)
        self.frequency_box.pack(side="left")
        self.frequency_slider = ParameterSlider(self.probe_controls, self.frequency, SliderRange(0, 1, .01))
        self.frequency_slider.pack(side="left", padx=(4, 0))
        self.frequency_slider.bind("<ButtonRelease-1>", lambda event: self.probe_entered())
        self.frequency_box.bind("<Return>", lambda event: self.probe_entered())
        self.button(self.probe_controls, text="探测", command=self.probe_entered).pack(side="left", padx=3)
        self.button(self.probe_controls, text="对准主频", command=self.strongest).pack(side="left", padx=3)
        self.button(self.probe_controls, text="偏开一格", command=self.offset).pack(side="left", padx=3)
        self.button(self.probe_controls, text="加入此项", command=self.add).pack(side="left", padx=3)
        self.button(self.probe_controls, text="移除此项", command=self.remove).pack(side="left", padx=3)
        self.full_reference = ttk.Checkbutton(self.probe_controls, text="完整参考", variable=self.reference,
                                              command=self.schedule)
        self.full_reference.pack(side="left", padx=3)
        self.example_controls = ttk.Frame(self.actions)
        self.button(self.example_controls, text="2 Hz + 7 Hz 对照", command=known_example).pack(side="left", padx=(0, 6))
        ttk.Label(self.example_controls, text="点击图中频率项，查看它如何从当前记录提取出来").pack(side="left")
        self.count_bar = ttk.Frame(self.actions)
        ttk.Label(self.count_bar, text="按能量由大到小叠加").pack(side="left", padx=(0, 6))
        self.button(self.count_bar, text="− 一项", command=self.previous_component).pack(side="left")
        self.count_box = ttk.Spinbox(self.count_bar, textvariable=self.count, from_=0, to=1,
                                    increment=1, width=7, command=self.apply_count)
        self.count_box.pack(side="left", padx=4)
        self.count_slider = ParameterSlider(self.count_bar, self.count, SliderRange(0, 1, 1))
        self.count_slider.pack(side="left", padx=(0, 4))
        self.count_slider.bind("<ButtonRelease-1>", lambda event: self.apply_count())
        self.count_box.bind("<Return>", lambda event: self.apply_count())
        self.button(self.count_bar, text="+ 下一项", command=self.next_component).pack(side="left")
        self.button(self.count_bar, text="全部还原", command=self.keep_everything).pack(side="left", padx=5)
        self.button(self.count_bar, text="从0项开始", command=self.clear_selection).pack(side="left", padx=3)
        self.button(self.count_bar, text="送到实际数据 →", command=self.send).pack(side="left", padx=3)
        timeline = ttk.Frame(self)
        timeline.pack(fill="x", pady=(2, 3))
        self.button(timeline, text="‹ 采样", width=7, command=lambda: self.step_sample(-1)).pack(side="left")
        self.button(timeline, text="采样 ›", width=7, command=lambda: self.step_sample(1)).pack(side="left", padx=3)
        self.quarter_button = self.button(timeline, text="约 1/4 圈", width=10, command=self.quarter_turn)
        self.time_scale = ttk.Scale(timeline, variable=self.time_value, from_=0., to=1., command=self.time_changed)
        self.time_scale.pack(side="left", fill="x", expand=True)
        ttk.Label(timeline, textvariable=self.time_note, width=26).pack(side="left", padx=6)
        ttk.Label(self, textvariable=self.caption, wraplength=900, foreground=colors["blue"]).pack(fill="x", pady=(2, 4))
        self.viewport = ttk.Frame(self)
        self.viewport.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(self.viewport, bg=colors["bg"], highlightthickness=0, height=360)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar = ttk.Scrollbar(self.viewport, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.bind("<MouseWheel>", self.wheel)
        self.canvas.bind("<ButtonPress-1>", self.drag_mapping)
        self.canvas.bind("<B1-Motion>", self.drag_mapping)
        self.canvas.bind("<Configure>", self.schedule)
        self.bind("<Destroy>", self._destroyed, add="+")
        self.update_controls()

    def button(self, parent, **kwargs):
        return ttk.Button(parent, style="Fourier.TButton", **kwargs)

    def update_controls(self):
        guided = self.view.get() == "逐项分解"
        for widget in (self.probe_controls, self.count_bar, self.example_controls):
            widget.pack_forget()
        if guided:
            self.steps.pack(side="left", fill="x", expand=True)
            active = {1: self.example_controls, 2: self.probe_controls, 3: self.count_bar}[self.stage.get()]
            self.quarter_button.pack_forget()
            self.full_reference.pack_forget()
        else:
            self.steps.pack_forget()
            active = self.probe_controls
            self.quarter_button.pack(side="left", padx=3, before=self.time_scale)
            self.full_reference.pack(side="left", padx=3)
        active.pack(side="left", fill="x", expand=True)

    def stage_changed(self):
        self.update_controls()
        self.update_caption()
        self.schedule()
        self.seek_to(self.progress)
        self.canvas.yview_moveto(0)

    def next_stage(self):
        self.stage.set(self.stage.get() % 3+1)
        self.stage_changed()

    def view_changed(self):
        self.update_controls()
        self.update_caption()
        self.schedule()
        self.seek_to(self.progress)
        self.canvas.yview_moveto(0)

    def seek_to(self, progress):
        if self.seek is not None:
            self.seek(max(0., min(1., float(progress))))
        else:
            self.pause()
            self.set_progress(max(0., min(1., float(progress))))

    def time_changed(self, value):
        if abs(float(value)-self.progress) > 1e-10:
            self.seek_to(float(value))

    def step_sample(self, direction):
        if self.spectrum is None:
            return
        n = len(self.spectrum["signal"])
        current = min(n-1, int(self.progress*n))
        target = max(0, min(n-1, current+direction))
        self.seek_to(1. if target == n-1 else (target+.25)/n)

    def quarter_turn(self):
        if self.probe is None:
            return
        if self.index == 0:
            self.seek_to(self.progress)
            self.caption.set("0 Hz 是均值，角度不随时间改变；可拖动时间确认输出保持恒定。")
            return
        n = len(self.spectrum["signal"])
        current = min(n-1, int(self.progress*n))
        advance = max(1, int(round(n/(4*self.index))))
        target = (current+advance) % n
        self.seek_to(1. if target == n-1 else (target+.25)/n)
        self.caption.set(f"按采样前进 {advance} 点，实际转角 {360*self.index*advance/n:.5g}°；取最近可用采样，未新增测量点。")

    def drag_mapping(self, event):
        if self.view.get() == "逐项分解":
            self.drag_decomposition(event)
            return
        if self.probe is None or self.view.get() != "映射投影" or "mapping_wave" not in self.regions:
            return
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        left, top, right, bottom, _, _ = self.regions["mapping_wave"]
        n = len(self.spectrum["signal"])
        if left <= x <= right and top <= y <= bottom:
            self.seek_to((x-left)/(right-left))
            return
        cx, cy, radius = self.regions["mapping_rotor"]
        if self.index and radius > 1 and abs(x-cx) <= radius+18 and abs(y-cy) <= radius+18:
            angle = math.atan2(x-cx, cy-y)
            period = n/self.index
            candidate = ((angle-self.probe["phase"]) % (2*np.pi))/(2*np.pi)*period
            current = min(n-1, int(self.progress*n))
            candidate += round((current-candidate)/period)*period
            target = max(0, min(n-1, int(round(candidate))))
            self.seek_to(1. if target == n-1 else (target+.25)/n)

    def drag_decomposition(self, event):
        if self.spectrum is None:
            return
        x, y = self.canvas.canvasx(event.x), self.canvas.canvasy(event.y)
        for k, left, top, right, bottom in self.regions.get("frequency_hits", []):
            if left <= x <= right and top <= y <= bottom:
                self.choose(k)
                self.stage.set(2)
                self.stage_changed()
                return
        for key in self.regions.get("cursor_graphs", []):
            left, top, right, bottom, *_ = self.regions[key]
            if left <= x <= right and top <= y <= bottom:
                self.seek_to((x-left)/(right-left))
                return

    def set_spectrum(self, spectrum):
        self.pause()
        self.spectrum = spectrum
        self.selected.clear()
        self.ranked_order = np.array([], dtype=int)
        self.energy = np.array([])
        self.count.set("0")
        self.progress = 0
        self.mapping_state = None
        self.time_value.set(0.)
        self.canvas.yview_moveto(0)
        self.remove_mean.set(False)
        if spectrum is None:
            self.probe = None
            self.time_note.set("尚无可用记录")
            self.caption.set("当前记录不能分解，请回实际数据页检查时间戳。")
            self.schedule()
            return
        ceiling, resolution = float(spectrum["frequency"][-1]), float(spectrum["resolution"])
        self.frequency_box.configure(to=ceiling, increment=resolution)
        self.frequency_slider.set_limits(SliderRange(0, ceiling, resolution))
        ranked = ranked_reconstruction(spectrum, 0)
        self.ranked_order, self.energy = ranked["order"], ranked["energy"]
        threshold = max(float(np.max(abs(spectrum["signal"]))) * 1e-12, 1e-300)
        significant = [int(k) for k in self.ranked_order if spectrum["amplitude"][k] > threshold]
        self.selected.update(significant[:3])
        self.count_box.configure(to=len(self.ranked_order))
        self.count_slider.set_limits(SliderRange(0, len(self.ranked_order), 1, bend=20))
        self.strongest()

    def strongest(self):
        if self.spectrum is None:
            return
        s = self.spectrum
        peak = int(self.ranked_order[0])
        # Do not manufacture a motion frequency from insignificant numerical bins.
        if s["amplitude"][peak] <= max(float(np.max(abs(s["signal"]))) * 1e-12, 1e-300):
            peak = 0
        self.choose(peak)

    def offset(self):
        if self.spectrum is not None:
            last = len(self.spectrum["coeff"])-1
            self.choose(self.index+1 if self.index < last else max(0, self.index-1))

    def probe_entered(self):
        if self.spectrum is None:
            return False
        try:
            value = float(self.frequency.get())
            if not math.isfinite(value) or not 0 <= value <= self.spectrum["sample_rate"]/2:
                raise ValueError("探测频率应在 0 与采样率一半之间。")
            index = min(len(self.spectrum["coeff"])-1, int(round(value/self.spectrum["resolution"])))
            self.choose(index)
            return True
        except ValueError as exc:
            self.caption.set(f"未切换：{exc}")
            return False

    def choose(self, index):
        self.pause()
        self.index = int(index)
        self.frequency.set(f"{self.spectrum['frequency'][index]:.8g}")
        self.probe = frequency_probe(self.spectrum, index, self.remove_mean.get())
        self.progress = 0
        self.rebuild()
        self.set_progress(0.)

    def mean_changed(self):
        if self.spectrum is not None:
            self.choose(self.index)

    def add(self):
        if self.spectrum is None:
            return
        if self.index == 0:
            self.remove_mean.set(False)
            self.choose(0)
            return
        self.seek_to(self.progress)
        self.selected.add(self.index)
        self.rebuild()

    def remove(self):
        if self.index == 0:
            self.remove_mean.set(True)
            self.mean_changed()
            return
        self.seek_to(self.progress)
        self.selected.discard(self.index)
        self.rebuild()

    def clear_selection(self):
        self.seek_to(self.progress)
        self.selected.clear()
        if self.spectrum is not None:
            self.rebuild()

    def apply_count(self):
        if self.spectrum is None:
            return False
        try:
            number = int(self.count.get())
            if not 0 <= number <= len(self.ranked_order):
                raise ValueError
        except (ValueError, tk.TclError):
            self.count.set(str(len(self.selected)))
            self.caption.set(f"未修改：分量数须为 0～{len(self.ranked_order)} 的整数。")
            return False
        progress = self.progress
        indices = self.ranked_order[:number]
        self.selected = set(map(int, indices))
        # The newly included component becomes the one inspected in step 2.
        if number:
            self.choose(int(indices[-1]))
        else:
            self.rebuild()
        self.seek_to(progress)
        return True

    def next_component(self):
        self.count.set(str(min(len(self.ranked_order), len(self.selected)+1)))
        return self.apply_count()

    def previous_component(self):
        self.count.set(str(max(0, len(self.selected)-1)))
        return self.apply_count()

    def keep_everything(self):
        self.count.set(str(len(self.ranked_order)))
        return self.apply_count()

    def rebuild(self):
        if self.probe is None:
            return
        s, p = self.spectrum, self.probe
        self.reconstructed, self.mask = reconstruct_selected(s, sorted(self.selected), not self.remove_mean.get())
        self.display_signal = p["signal"]
        self.residual = self.display_signal-self.reconstructed
        self.rms = float(np.sqrt(np.mean((self.reconstructed-self.display_signal)**2)))
        self.count.set(str(len(self.selected)))
        ac_energy = float(np.sum(self.energy[1:]))
        captured = float(np.sum(self.energy[list(self.selected)])) if self.selected else 0.
        self.explained_energy = min(1., max(0., captured/ac_energy)) if ac_energy > 0 else 1.
        self.selection_order = [int(k) for k in self.ranked_order if k in self.selected]
        # Cache the previous sum once; animation never loops over all bins.
        self.previous_sum = self.reconstructed.copy()
        self.change_wave = p["wave"] if self.index in self.selected and self.index else np.zeros_like(self.reconstructed)
        self.previous_sum -= self.change_wave
        self.update_caption()
        self.schedule()

    def update_caption(self):
        if self.probe is None:
            return
        s, p = self.spectrum, self.probe
        dc = "均值已去除" if self.remove_mean.get() else "均值保留"
        self.caption.set(f"已叠加 {len(self.selected)}/{len(self.ranked_order)} 项 · 残差 RMS {self.rms:.5g} · 波动能量 {self.explained_energy:.1%} · {dc} · 观察 {p['frequency']:.5g} Hz（间隔 {s['resolution']:.4g} Hz）")
        if self.view.get() == "逐项分解" and self.stage.get() == 2:
            self.caption.set(f"整段平均 cos 路 {p['coefficient'].real:.5g} / sin 路 {-p['coefficient'].imag:.5g} → 权重 a={p['cosine_weight']:.5g}，b={p['sine_weight']:.5g} → 本项幅值 {p['amplitude']:.5g}（{p['frequency']:.5g} Hz）")
        if not self.selected:
            self.caption.set(f"当前只保留{'0' if self.remove_mean.get() else '均值'}，所以重建为直线。到第③步点“+ 下一项”开始叠加；RMS {self.rms:.5g}。")
        if np.all(s["signal"] == s["signal"][0]):
            self.caption.set("这段记录的数字完全相同，只有 0 Hz 均值。可先点“两频率对照”看有变化的信号如何分解。")

    def send(self):
        if self.spectrum is not None:
            self.apply_selection(sorted(self.selected), self.remove_mean.get())

    def schedule(self, event=None):
        if not self.dead and self.pending is None:
            self.pending = self.after_idle(self.draw)

    def wheel(self, event):
        minimum = self.minimum_height()
        if self.canvas.winfo_height() < minimum:
            self.canvas.yview_scroll(-int(event.delta/120), "units")
            return "break"

    def _text(self, x, y, text, **kwargs):
        font = kwargs.pop("font", (self.font, 9))
        self.canvas.create_text(x, y, text=text, fill=self.colors["ink"], anchor="nw",
                                font=font, **kwargs)

    def minimum_height(self):
        if self.view.get() == "逐项分解":
            return {1: 440, 2: 650, 3: 540}[self.stage.get()]
        return 580 if self.view.get() == "映射投影" else 360

    def _line(self, x, y, color, width=1.5, dash=None, tag=None):
        if len(x) < 2:
            return
        args = {"fill": self.colors[color], "width": 1 if dash else width}
        if dash:
            args["dash"] = dash
        if tag:
            args["tags"] = tag
        self.canvas.create_line(*np.column_stack((x, y)).ravel().tolist(), **args)

    def _plot(self, rect, series, value_range=None):
        left, top, right, bottom = rect
        n = len(self.spectrum["signal"])
        ys = np.concatenate([np.asarray(v) for _, v, _ in series])
        if value_range is None:
            lo, hi = float(np.min(ys)), float(np.max(ys))
            span = max(hi-lo, max(abs(lo), abs(hi))*1e-3, 1e-12)
            lo, hi = lo-span*.12, hi+span*.12
        else:
            lo, hi = value_range
        self.canvas.create_line(left, bottom, right, bottom, fill=self.colors["line"])
        zero = bottom-(0-lo)/(hi-lo)*(bottom-top)
        if top <= zero <= bottom:
            self.canvas.create_line(left, zero, right, zero, fill=self.colors["grid"])
        for color, values, dashed in series:
            pairs = np.asarray(Plot.sampled(list(range(n)), list(values)))
            x = left+pairs[:, 0]/(n-1)*(right-left)
            y = bottom-(pairs[:, 1]-lo)/(hi-lo)*(bottom-top)
            self._line(x, y, color, dash=(4, 3) if dashed else None)
        return (left, top, right, bottom, lo, hi)

    def draw(self):
        self.pending = None
        if self.dead:
            return
        c = self.canvas
        c.delete("all")
        w, h = c.winfo_width(), c.winfo_height()
        if w < 50 or h < 50:
            return
        minimum = self.minimum_height()
        if h < minimum and not self.scrollbar.winfo_manager():
            self.scrollbar.pack(side="right", fill="y", before=self.canvas)
            self.schedule()
        elif h >= minimum and self.scrollbar.winfo_manager():
            self.scrollbar.pack_forget()
            self.schedule()
        h = max(minimum, h)
        c.configure(scrollregion=(0, 0, w, h))
        self.regions = {}
        if self.probe is None:
            self._text(20, 20, "先读取记录；时间不规则时请回实际数据页检查。")
            return
        if self.view.get() == "逐项分解":
            draw_decomposition(self, w, h)
            self.set_progress(self.progress)
            return
        if self.view.get() == "映射投影":
            self.draw_mapping(w, h)
            return
        gap = 8
        cw, ch = (w-gap)/2, (h-gap)/2
        for x, y, title in ((0, 0, "① 同一段时间信号"), (cw+gap, 0, "② 按探测频率卷绕，再求平均"),
                            (0, ch+gap, "③ 取出的这个频率 → 投影成波形"), (cw+gap, ch+gap, "④ 把选中的频率相加，重建原始信号")):
            c.create_rectangle(x+1, y+1, x+cw-1, y+ch-1, fill=self.colors["card"], outline=self.colors["line"])
            self._text(x+10, y+7, title, font=(self.font, 10, "bold"))
        p, s = self.probe, self.spectrum
        all_values = np.r_[self.display_signal, p["wave"], self.reconstructed, 0.]
        extent = max(float(np.max(abs(all_values))), 1e-12)
        value_range = (-extent*1.12, extent*1.12)
        self._text(10, 29, f"橙线：{'减去均值后的记录' if self.remove_mean.get() else '当前原始记录'}；黄点：同一个采样时刻")
        self.regions["raw"] = self._plot((42, 54, cw-15, ch-18), [("orange", self.display_signal, False)], value_range)
        self._text(cw+gap+10, 29, "蓝点：全段平均；绿线：当前累计平均")
        cx, cy = cw+gap+cw*.48, 54+(ch-68)/2
        radius = max(float(np.max(abs(p["signal"]))), 1e-12)
        scale = max(8, min(cw*.34, (ch-90)/2))/radius
        self.regions["winding"] = (cx, cy, scale)
        r = radius*scale
        c.create_oval(cx-r, cy-r, cx+r, cy+r, outline=self.colors["grid"])
        c.create_line(cx-r, cy, cx+r, cy, fill=self.colors["line"])
        c.create_line(cx, cy-r, cx, cy+r, fill=self.colors["line"])
        ii = np.unique(np.linspace(0, len(p["wound"])-1, min(len(p["wound"]), 1400)).astype(int))
        z = p["wound"][ii]
        self._line(cx+z.real*scale, cy-z.imag*scale, "raw", width=1)
        mean = p["coefficient"]
        mx, my = cx+mean.real*scale, cy-mean.imag*scale
        c.create_line(cx, cy, mx, my, fill=self.colors["blue"], width=3, arrow="last")
        c.create_oval(mx-4, my-4, mx+4, my+4, fill=self.colors["blue"], outline=self.colors["card"])
        self._text(cw+gap+10, ch-20, f"平均距中心 {abs(mean):.5g}；接近 0 表示此格点贡献小。")
        y0 = ch+gap
        weak = p["amplitude"] <= max(float(np.max(abs(p["signal"]))) * 1e-12, 1e-300)
        boundary = self.index == len(s["coeff"])-1 and len(s["signal"]) % 2 == 0
        phase_text = "相位无可靠意义" if weak else "边界相位不唯一" if boundary else f"相位 {math.degrees(p['phase']):.4g}°"
        self._text(10, y0+29, f"幅值 {p['amplitude']:.5g}（平均距离×{p['factor']}）· {phase_text} · 单频量程")
        rotor_width = min(cw*.38, max(70, ch-42))
        graph_height = max(12, min(ch-72, rotor_width-16))
        graph_top = y0+54+(ch-72-graph_height)/2
        component_extent = p["amplitude"]*1.2 if not weak else extent*1.2
        component_range = (-component_extent, component_extent)
        self.regions["component"] = self._plot((rotor_width+8, graph_top, cw-15, graph_top+graph_height),
                                               [("purple", p["wave"], False)], component_range)
        rcx, rcy = rotor_width/2, graph_top+graph_height/2
        actual_radius = graph_height/(2*component_extent)*p["amplitude"]
        self.regions["rotor"] = (rcx, rcy, actual_radius)
        if actual_radius > .5:
            c.create_oval(rcx-actual_radius, rcy-actual_radius, rcx+actual_radius, rcy+actual_radius, outline=self.colors["purple"])
        c.create_line(rcx, graph_top, rcx, graph_top+graph_height, fill=self.colors["line"])
        self._text(8, y0+ch-17, "从上方计相位；竖直投影就是波形值。")
        self._text(cw+gap+10, y0+29, f"橙虚线：原始  蓝实线：累计 {len(self.selected)} 项 + {'0' if self.remove_mean.get() else '均值'}")
        self.regions["sum"] = self._plot((cw+gap+42, y0+54, w-15, y0+ch-18),
            [("blue", self.reconstructed, False), ("orange", self.display_signal, True)], value_range)
        self.set_progress(self.progress)

    def _cached_trace(self, values, region):
        left, top, right, bottom, lo, hi = region
        n = len(values)
        pairs = np.asarray(Plot.sampled(list(range(n)), list(values)))
        return (pairs[:, 0], left+pairs[:, 0]/(n-1)*(right-left),
                bottom-(pairs[:, 1]-lo)/(hi-lo)*(bottom-top))

    def draw_mapping(self, w, h):
        c, p, s = self.canvas, self.probe, self.spectrum
        top = 120.
        bottom = min(380., max(310., h*.53))
        h = max(float(h), bottom+260.)
        c.configure(scrollregion=(0, 0, w, h))
        c.create_rectangle(1, 1, w-1, h-1, fill=self.colors["card"], outline=self.colors["line"])
        coeff = p["coefficient"]
        weak = p["amplitude"] <= max(float(np.max(abs(p["signal"]))) * 1e-12, 1e-300)
        boundary = self.index == len(s["coeff"])-1 and len(s["signal"]) % 2 == 0
        phase_note = "φ无意义（幅值近0）" if weak else f"φ={math.degrees(p['phase']):.4g}°" + ("（仅采样分量）" if boundary else "")
        self._text(12, 9, f"① 整段 {len(s['signal'])} 点求平均 C={coeff.real:.4g}{coeff.imag:+.4g}i → A={p['factor']}×|C|={p['amplitude']:.5g}，{phase_note}")
        self._text(12, 77, "② 拖动圆端点 / 右侧波形 / 时间滑块：E → 投影 Q → 同高度的波形点 P", font=(self.font, 10, "bold"))
        # A component has its own units-per-pixel. Never shrink its circle by
        # the unrelated peak value of the full raw record.
        extent = p["amplitude"] if not weak else max(float(np.max(abs(p["signal"]))), 1e-12)
        lo, hi = -extent*1.2, extent*1.2
        unit = (bottom-top)/(hi-lo)
        cx, cy = max(100., w*.15), (top+bottom)/2
        ref_radius = extent*unit
        radius = p["amplitude"]*unit
        axis_x = cx+ref_radius+24
        left, right = max(axis_x+55, w*.34), w-30
        region = (left, top, right, bottom, lo, hi)
        self.regions["mapping_wave"] = region
        self.regions["mapping_rotor"] = (cx, cy, radius)
        self.regions["mapping_axis"] = (axis_x, unit)
        if radius > .5:
            c.create_oval(cx-radius, cy-radius, cx+radius, cy+radius,
                          outline=self.colors["purple"], width=2)
        c.create_line(cx-ref_radius-8, cy, cx+ref_radius+8, cy, fill=self.colors["line"])
        c.create_line(cx, top, cx, bottom, fill=self.colors["line"])
        c.create_line(axis_x, top, axis_x, bottom, fill=self.colors["orange"], width=2)
        self._text(cx-ref_radius, top-18, f"半径 A={p['amplitude']:.5g}；从上方顺时针计角")
        self._text(axis_x-12, bottom+5, "y 轴")
        self._text(cx-ref_radius, bottom+5, "辅助横坐标 = A·sin θ")
        c.create_line(left, top, left, bottom, fill=self.colors["line"])
        c.create_line(left, cy, right, cy, fill=self.colors["line"])
        self._text(left+3, top-18, "这一条分量由投影逐点画出；横轴是时间")
        self._text(left, bottom+4, "0 s")
        c.create_text(right, bottom+4, text=f"{(len(s['signal'])-1)/s['sample_rate']:.5g} s", anchor="ne", fill=self.colors["ink"], font=(self.font, 9))
        self.mapping_trace = self._cached_trace(p["wave"], region)
        if self.reference.get():
            self._line(self.mapping_trace[1], self.mapping_trace[2], "raw", dash=(3, 4))
        mini_top, mini_bottom = bottom+78., h-28.
        combined_extent = max(float(np.max(abs(self.display_signal))), float(np.max(abs(self.reconstructed))), 1e-12)*1.2
        self.regions["mapping_sum"] = (left, mini_top, right, mini_bottom, -combined_extent, combined_extent)
        self.sum_trace = self._cached_trace(self.reconstructed, self.regions["mapping_sum"])
        raw_trace = self._cached_trace(self.display_signal, self.regions["mapping_sum"])
        self._line(raw_trace[1], raw_trace[2], "orange", width=1, dash=(3, 4))
        self._text(12, mini_top+6, "③ 已加入分量的投影相加", font=(self.font, 10, "bold"))
        reference_note = "去均值输入" if self.remove_mean.get() else "原始对照"
        self._text(12, mini_top+26, "蓝线：累计输出；橙虚线："+reference_note)
        self.set_progress(self.progress)

    def _draw_partial(self, cached, i, endpoint, color):
        indices, xs, ys = cached
        keep = indices <= i
        self._line(np.r_[xs[keep], endpoint[0]], np.r_[ys[keep], endpoint[1]], color, width=3, tag=("moving", "mapping_trace_"+color))

    def draw_mapping_motion(self, i, frame):
        c, p, s = self.canvas, self.probe, self.spectrum
        c.delete("moving")
        left, top, right, bottom, lo, hi = self.regions["mapping_wave"]
        cx, cy, radius = self.regions["mapping_rotor"]
        axis_x, unit = self.regions["mapping_axis"]
        theta = float(p["angle"][i])
        value = float(p["wave"][i])
        ex, ey = cx+radius*math.sin(theta), cy-radius*math.cos(theta)
        px = left+i/(len(s["signal"])-1)*(right-left)
        py = bottom-(value-lo)/(hi-lo)*(bottom-top)
        self._draw_partial(self.mapping_trace, i, (px, py), "purple")
        c.create_polygon(cx, cy, cx, ey, ex, ey, fill=self.colors["field"], outline="", tags="moving")
        c.create_line(cx, cy, cx, ey, fill=self.colors["orange"], width=3, tags="moving")
        c.create_line(cx, ey, ex, ey, fill=self.colors["green"], width=2, dash=(4, 3), tags="moving")
        c.create_line(cx, cy, ex, ey, fill=self.colors["purple"], width=3, arrow="last", tags=("moving", "mapping_vector"))
        c.create_line(ex, ey, axis_x, ey, fill=self.colors["green"], width=2, dash=(5, 3), arrow="last", tags=("moving", "mapping_project"))
        c.create_line(axis_x, ey, px, py, fill=self.colors["orange"], width=2, dash=(5, 3), arrow="last", tags=("moving", "mapping_link"))
        c.create_line(axis_x, cy, axis_x, ey, fill=self.colors["orange"], width=5, tags="moving")
        c.create_line(px, top, px, bottom, fill=self.colors["line"], dash=(3, 3), tags="moving")
        for x, y, color, label, dy in ((ex, ey, "purple", "E：圆端点", -20), (axis_x, ey, "orange", f"Q：{value:.4g}", 8),
                                       (px, py, "purple", "P(t,y)", -20)):
            c.create_oval(x-5, y-5, x+5, y+5, fill=self.colors[color], outline=self.colors["ink"], tags="moving")
            c.create_text(min(right-60, x+7), y+dy, text=label, anchor="nw", fill=self.colors[color], font=(self.font, 9, "bold"), tags="moving")
        if radius > 3:
            arc = min(radius*.42, 24)
            degrees = math.degrees(theta) % 360
            c.create_arc(cx-arc, cy-arc, cx+arc, cy+arc, start=90, extent=-degrees,
                         style="arc", outline=self.colors["orange"], width=2, tags="moving")
            c.create_text(cx+arc+5, cy-arc-4, text="θ", anchor="sw", fill=self.colors["orange"], font=(self.font, 10), tags="moving")
        t = frame["t"]
        c.create_text(12, 31, anchor="nw", text=f"t={t:.6g} s → θ=2π×{frame['frequency']:.6g}×{t:.6g} + ({frame['phase']:.6g}) = {theta:.6g} rad",
                      fill=self.colors["ink"], font=(self.font, 10), tags="moving")
        c.create_text(12, 53, anchor="nw", text=f"投影 y=A·cos θ={frame['amplitude']:.6g}×cos({theta:.6g})={value:.6g} → P=({t:.6g} s, {value:.6g})",
                      fill=self.colors["purple"], font=(self.font, 10, "bold"), tags="moving")
        terms = frame["terms"]
        pieces = [f"均值 {frame['mean']:.5g}"]
        pieces += [f"({s['frequency'][k]:.4g} Hz：{v:+.5g})" for k, v in terms[:4]]
        if frame["other_count"]:
            pieces.append(f"其余 {frame['other_count']} 项：{frame['other_sum']:+.5g}")
        text = " + ".join(pieces)+f" = 累计输出 {self.reconstructed[i]:.6g}；原始测量 {frame['raw']:.6g}"
        if self.index and self.index not in self.selected:
            text += "（当前观察分量尚未加入）"
        c.create_text(12, self.regions["mapping_sum"][1]-40, text=text, anchor="nw", fill=self.colors["blue"], font=(self.font, 9), width=c.winfo_width()-24, tags="moving")
        sl, st, sr, sb, slo, shi = self.regions["mapping_sum"]
        sy = sb-(self.reconstructed[i]-slo)/(shi-slo)*(sb-st)
        self._draw_partial(self.sum_trace, i, (px, sy), "blue")
        c.create_oval(px-4, sy-4, px+4, sy+4, fill=self.colors["blue"], outline=self.colors["ink"], tags="moving")

    def set_progress(self, progress):
        self.progress = max(0., min(1., float(progress)))
        if self.dead or self.probe is None:
            return
        n = len(self.spectrum["signal"])
        i = min(n-1, max(0, int(self.progress*n)))
        # Full-record reconstruction is cached by rebuild(). Even with 75,000
        # selected bins, one animation tick calculates at most four terms.
        self.mapping_state = projection_frame(self.spectrum, self.index, i, self.selection_order[:4], self.remove_mean.get())
        self.mapping_state["other_count"] = max(0, len(self.selected)-4)
        self.mapping_state["other_sum"] = float(self.reconstructed[i]-self.mapping_state["sum"]) if len(self.selected) > 4 else 0.
        self.mapping_state["sum"] = float(self.reconstructed[i])
        self.time_value.set(self.progress)
        self.time_note.set(f"采样 {i+1}/{n} · t={self.mapping_state['t']:.5g} s")
        if self.pending is not None:
            return
        if self.view.get() == "逐项分解":
            draw_decomposition_cursor(self, i)
            return
        if self.view.get() == "映射投影":
            if "mapping_wave" in self.regions:
                self.draw_mapping_motion(i, self.mapping_state)
            return
        if "raw" not in self.regions:
            return
        c = self.canvas
        c.delete("moving")
        p = self.probe
        component_dot = None
        for key, value in (("raw", p["signal"][i]), ("component", p["wave"][i]), ("sum", self.reconstructed[i])):
            left, top, right, bottom, lo, hi = self.regions[key]
            x = left+i/(n-1)*(right-left)
            y = bottom-(value-lo)/(hi-lo)*(bottom-top)
            c.create_line(x, top, x, bottom, fill=self.colors["line"], dash=(3, 3), tags="moving")
            c.create_oval(x-3, y-3, x+3, y+3, fill=self.colors["accent"], outline=self.colors["ink"], tags="moving")
            if key == "component":
                component_dot = (x, y)
        cx, cy, scale = self.regions["winding"]
        z = p["wound"][i]
        x, y = cx+z.real*scale, cy-z.imag*scale
        c.create_oval(x-3, y-3, x+3, y+3, fill=self.colors["accent"], outline=self.colors["ink"], tags="moving")
        partial = p["prefix_mean"][i]
        c.create_line(cx, cy, cx+partial.real*scale, cy-partial.imag*scale,
                      fill=self.colors["green"], dash=(3, 3), tags="moving")
        rcx, rcy, rr = self.regions["rotor"]
        # Phase is measured clockwise from the top, so the vertical projection
        # equals A*cos(angle), exactly the wave's current sample value.
        angle = p["angle"][i]
        x, y = rcx+rr*math.sin(angle), rcy-rr*math.cos(angle)
        c.create_line(rcx, rcy, x, y, fill=self.colors["purple"], width=2, arrow="last", tags="moving")
        c.create_line(rcx, y, component_dot[0], component_dot[1], fill=self.colors["orange"], dash=(3, 3), tags="moving")

    def shutdown(self):
        self.dead = True
        if self.pending is not None:
            self.after_cancel(self.pending)
            self.pending = None

    def _destroyed(self, event):
        if event.widget is self:
            self.shutdown()
