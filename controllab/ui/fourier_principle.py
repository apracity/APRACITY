"""One record, one frequency: winding, projection and additive reconstruction."""
from __future__ import annotations

import math
import tkinter as tk
from tkinter import ttk

import numpy as np

from controllab.core.fourier_lab import frequency_probe, reconstruct_selected
from controllab.ui.plot_widget import Plot


class FourierPrinciple(ttk.Frame):
    def __init__(self, parent, colors, font, read_current, known_example, apply_selection, pause):
        super().__init__(parent)
        self.colors, self.font = colors, font
        self.apply_selection, self.pause = apply_selection, pause
        self.spectrum = self.probe = None
        self.selected = set()
        self.progress = 0.0
        self.pending = None
        self.dead = False
        self.index = 0
        self.regions = {}
        self.frequency = tk.StringVar(value="0")
        self.remove_mean = tk.BooleanVar(value=False)
        self.caption = tk.StringVar(value="读取一段记录，再试着对准它的频率。")
        first = ttk.Frame(self)
        first.pack(fill="x", pady=(5, 3))
        ttk.Button(first, text="读取当前记录", command=read_current).pack(side="left")
        ttk.Button(first, text="先看 2 Hz + 7 Hz 对照", command=known_example).pack(side="left", padx=6)
        ttk.Label(first, text="先对准主频，再偏开一格；小窗口可滚动图区。").pack(side="left", padx=5)
        controls = ttk.Frame(self)
        controls.pack(fill="x", pady=3)
        ttk.Label(controls, text="探测频率 / Hz").pack(side="left", padx=(0, 6))
        self.frequency_box = ttk.Spinbox(controls, textvariable=self.frequency, from_=0, to=1e6,
                                         increment=.5, width=9, command=self.probe_entered)
        self.frequency_box.pack(side="left")
        self.frequency_box.bind("<Return>", lambda event: self.probe_entered())
        ttk.Button(controls, text="探测", width=5, command=self.probe_entered).pack(side="left", padx=4)
        ttk.Button(controls, text="对准主频", width=8, command=self.strongest).pack(side="left", padx=3)
        ttk.Button(controls, text="偏开一格", width=8, command=self.offset).pack(side="left", padx=3)
        ttk.Checkbutton(controls, text="先减均值，只看波动", variable=self.remove_mean,
                        command=self.mean_changed).pack(side="left", padx=8)
        reconstruction = ttk.Frame(self)
        reconstruction.pack(fill="x", pady=3)
        for title, callback in (("加入这个频率 ↓", self.add), ("移除这个频率", self.remove),
                                ("清空重建", self.clear_selection), ("把自选结果送到分解页 →", self.send)):
            ttk.Button(reconstruction, text=title, command=callback).pack(side="left", padx=(0, 5))
        ttk.Label(self, textvariable=self.caption, wraplength=900, foreground=colors["blue"]).pack(fill="x", pady=(2, 4))
        self.viewport = ttk.Frame(self)
        self.viewport.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(self.viewport, bg=colors["bg"], highlightthickness=0, height=360)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar = ttk.Scrollbar(self.viewport, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.bind("<MouseWheel>", self.wheel)
        self.canvas.bind("<Configure>", self.schedule)
        self.bind("<Destroy>", self._destroyed, add="+")

    def set_spectrum(self, spectrum):
        self.pause()
        self.spectrum = spectrum
        self.selected.clear()
        self.progress = 0
        self.canvas.yview_moveto(0)
        self.remove_mean.set(False)
        if spectrum is None:
            self.probe = None
            self.caption.set("当前记录不能分解，请回实际数据页检查时间戳。")
            self.schedule()
            return
        self.frequency_box.configure(to=spectrum["frequency"][-1], increment=spectrum["resolution"])
        self.strongest()

    def strongest(self):
        if self.spectrum is None:
            return
        s = self.spectrum
        peak = int(s["order"][0])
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
        if len(self.selected) >= 32 and self.index not in self.selected:
            self.caption.set("原理联动最多自选 32 项；完整频段处理可回实际数据页。")
            return
        self.selected.add(self.index)
        self.rebuild()

    def remove(self):
        if self.index == 0:
            self.remove_mean.set(True)
            self.mean_changed()
            return
        self.selected.discard(self.index)
        self.rebuild()

    def clear_selection(self):
        self.selected.clear()
        if self.spectrum is not None:
            self.rebuild()

    def rebuild(self):
        if self.probe is None:
            return
        s, p = self.spectrum, self.probe
        self.reconstructed, self.mask = reconstruct_selected(s, sorted(self.selected), not self.remove_mean.get())
        self.display_signal = p["signal"]
        self.rms = float(np.sqrt(np.mean((self.reconstructed-self.display_signal)**2)))
        items = ", ".join(f"{s['frequency'][k]:.4g}" for k in sorted(self.selected)[:6])
        if len(self.selected) > 6:
            items += f"…共 {len(self.selected)} 项"
        items = items+" Hz" if items else "尚未加入"
        dc = "均值已去除" if self.remove_mean.get() else "均值保留"
        reference = "去均值输入" if self.remove_mean.get() else "原始输入"
        self.caption.set(f"探测 {p['frequency']:.5g} Hz（格点间隔 {s['resolution']:.4g} Hz） · 已加入：{items} · {dc} · RMS（对{reference}）{self.rms:.5g}")
        if np.all(s["signal"] == s["signal"][0]):
            self.caption.set("这段记录的数字完全相同，只有 0 Hz 均值。可先点“两频率对照”看有变化的信号如何分解。")
        self.schedule()

    def send(self):
        if self.spectrum is not None:
            self.apply_selection(sorted(self.selected), self.remove_mean.get())

    def schedule(self, event=None):
        if not self.dead and self.pending is None:
            self.pending = self.after_idle(self.draw)

    def wheel(self, event):
        if self.canvas.winfo_height() < 360:
            self.canvas.yview_scroll(-int(event.delta/120), "units")
            return "break"

    def _text(self, x, y, text, **kwargs):
        font = kwargs.pop("font", (self.font, 9))
        self.canvas.create_text(x, y, text=text, fill=self.colors["ink"], anchor="nw",
                                font=font, **kwargs)

    def _line(self, x, y, color, width=1.5, dash=None, tag=None):
        if len(x) < 2:
            return
        args = {"fill": self.colors[color], "width": width}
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
        if h < 360 and not self.scrollbar.winfo_manager():
            self.scrollbar.pack(side="right", fill="y", before=self.canvas)
            self.schedule()
        elif h >= 360 and self.scrollbar.winfo_manager():
            self.scrollbar.pack_forget()
            self.schedule()
        h = max(360, h)
        c.configure(scrollregion=(0, 0, w, h))
        if self.probe is None:
            self._text(20, 20, "先读取记录；时间不规则时请回实际数据页检查。")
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
        self._text(10, y0+29, f"幅值 {p['amplitude']:.5g}（平均距离×{p['factor']}）· {phase_text}")
        rotor_width = min(cw*.38, max(70, ch-42))
        graph_height = max(12, min(ch-72, rotor_width-16))
        graph_top = y0+54+(ch-72-graph_height)/2
        self.regions["component"] = self._plot((rotor_width+8, graph_top, cw-15, graph_top+graph_height),
                                               [("purple", p["wave"], False)], value_range)
        rcx, rcy = rotor_width/2, graph_top+graph_height/2
        actual_radius = graph_height/(value_range[1]-value_range[0])*p["amplitude"]
        self.regions["rotor"] = (rcx, rcy, actual_radius)
        if actual_radius > .5:
            c.create_oval(rcx-actual_radius, rcy-actual_radius, rcx+actual_radius, rcy+actual_radius, outline=self.colors["purple"])
        c.create_line(rcx, graph_top, rcx, graph_top+graph_height, fill=self.colors["line"])
        self._text(8, y0+ch-17, "从上方计相位；竖直投影就是波形值。")
        self._text(cw+gap+10, y0+29, f"橙虚线：原始  蓝实线：累计 {len(self.selected)} 项 + {'0' if self.remove_mean.get() else '均值'}")
        self.regions["sum"] = self._plot((cw+gap+42, y0+54, w-15, y0+ch-18),
            [("blue", self.reconstructed, False), ("orange", self.display_signal, True)], value_range)
        self.set_progress(self.progress)

    def set_progress(self, progress):
        self.progress = float(progress)
        if self.dead or self.probe is None or "raw" not in self.regions:
            return
        c = self.canvas
        c.delete("moving")
        n = len(self.spectrum["signal"])
        i = min(n-1, max(0, int(progress*n)))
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
