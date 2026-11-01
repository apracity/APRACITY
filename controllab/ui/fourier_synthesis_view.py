"""Synchronized phasors, projections and time traces for the applied components."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import numpy as np


class SynthesisAnimation(ttk.Frame):
    def __init__(self, parent, colors, font, seek):
        super().__init__(parent)
        self.colors, self.font, self.seek = colors, font, seek
        self.components = ()
        self.progress = 0.
        self.frame = None
        self.regions = {}
        self.traces = []
        self.selected = tk.StringVar(value="1")
        self.reference = tk.BooleanVar(value=True)
        controls = ttk.Frame(self)
        controls.pack(fill="x", pady=(4, 6))
        ttk.Label(controls, text="高亮分量").pack(side="left")
        self.selector = ttk.Combobox(controls, textvariable=self.selected, state="readonly", width=5)
        self.selector.pack(side="left", padx=5)
        self.selector.bind("<<ComboboxSelected>>", lambda event: self.draw())
        ttk.Checkbutton(controls, text="显示完整参考", variable=self.reference,
                        command=self.draw).pack(side="left", padx=8)
        ttk.Label(controls, text="点击 / 拖动波形定位时间", foreground=colors["muted"]).pack(side="right")
        viewport = ttk.Frame(self)
        viewport.pack(fill="both", expand=True)
        self.canvas = tk.Canvas(viewport, background=colors["card"], highlightthickness=1,
                                highlightbackground=colors["line"], height=500)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.scrollbar = ttk.Scrollbar(viewport, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=self.scrollbar.set)
        self.canvas.bind("<Configure>", lambda event: self.draw())
        self.canvas.bind("<ButtonPress-1>", self.drag)
        self.canvas.bind("<B1-Motion>", self.drag)
        self.canvas.bind("<MouseWheel>", lambda event: self.canvas.yview_scroll(-int(event.delta/120), "units"))

    def color(self, index):
        return self.colors[("green", "purple", "orange", "blue")[index % 4]]

    def set_data(self, components, duration):
        self.components, self.duration = tuple(components), float(duration)
        self.times = np.linspace(0., self.duration, 1601)
        self.waves = np.asarray([c.amplitude*np.cos(2*np.pi*c.frequency*self.times+np.deg2rad(c.phase))
                                 for c in self.components])
        self.total = np.sum(self.waves, axis=0)
        # Cached row indices belong to the previous component list. Clear them
        # before computing the new frame (for example, square wave -> sine).
        self.regions, self.traces = {}, []
        self.selector.configure(values=tuple(str(i+1) for i in range(len(self.components))))
        if not self.selected.get().isdigit() or not 1 <= int(self.selected.get()) <= len(self.components):
            self.selected.set("1")
        self.set_progress(0.)
        self.draw()

    def text(self, x, y, value, **kwargs):
        return self.canvas.create_text(x, y, text=value, anchor="nw", fill=kwargs.pop("fill", self.colors["ink"]),
                                       font=kwargs.pop("font", (self.font, 10)), **kwargs)

    def draw(self):
        if not self.components:
            return
        cv, p = self.canvas, self.colors
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 300 or h < 240:
            return
        cv.delete("all")
        self.regions, self.traces = {}, []
        self.text(14, 10, "① 各圆首尾相接 → ② 末端高度相加 → ③ 画出输出波形", font=(self.font, 12, "bold"), width=w-28)
        self.text(14, 39, "合成信号 · 连续参考：半径 = 振幅，转速 = 频率，起始角 = 相位。", width=w-28, fill=p["muted"], font=(self.font, 9))
        top, bottom = 84., max(174., min(310., h-65.))
        zero = (top+bottom)/2
        radius = max(sum(c.amplitude for c in self.components), 1e-9)
        cx = w*.19
        unit = min(w*.16, (bottom-top)*.44)/radius
        left, right = w*.43, w-24.
        self.regions["output"] = (left, top, right, bottom)
        self.regions["rotor"] = (cx, zero, unit)
        self.text(14, 63, "旋转圆：从上方顺时针计角", fill=p["muted"], font=(self.font, 9))
        self.text(left, 63, "输出 y(t) = Σ A·cos(2πft + φ)", font=(self.font, 10, "bold"))
        cv.create_line(cx, top, cx, bottom, fill=p["line"])
        cv.create_line(cx-radius*unit, zero, cx+radius*unit, zero, fill=p["line"])
        cv.create_line(left, top, left, bottom, fill=p["line"])
        cv.create_line(left, zero, right, zero, fill=p["line"])
        for value, yy in ((radius, zero-radius*unit), (0., zero), (-radius, zero+radius*unit)):
            cv.create_text(left-5, yy, text=f"{value:.3g}", anchor="e", font=(self.font, 8), fill=p["muted"])
        self.text(left, bottom+3, "0 s", font=(self.font, 9))
        cv.create_text(right, bottom+3, text=f"{self.duration:g} s", anchor="ne", fill=p["muted"], font=(self.font, 9))
        xs = left+self.times/self.duration*(right-left)
        ys = zero-self.total*unit
        self.traces.append((xs, ys, p["blue"], None))
        if self.reference.get():
            cv.create_line(*np.column_stack((xs, ys)).ravel().tolist(), fill=p["raw"], dash=(3, 4))
        # The selected component is always visible, including in a 32-term sum.
        selected = int(self.selected.get())-1
        slots = min(4, len(self.components))
        indices = list(range(min(slots, len(self.components))))
        if selected not in indices:
            indices[-1] = selected
        row_top = bottom+83
        content_height = max(h, row_top+len(indices)*59+25)
        cv.configure(scrollregion=(0, 0, w, content_height))
        if content_height > h+1:
            self.scrollbar.pack(side="right", fill="y")
        else:
            self.scrollbar.pack_forget()
        self.text(14, bottom+53, f"分量投影（各行独立量程） · 显示 {len(indices)}/{len(self.components)} 项，全部参与相加", fill=p["muted"], font=(self.font, 9), width=w-28)
        for row, index in enumerate(indices):
            c, color = self.components[index], self.color(index)
            yy = row_top+row*59
            self.text(14, yy-10, f"{index+1}  f={c.frequency:g} Hz  A={c.amplitude:g}  φ={c.phase:g}°",
                      fill=color, font=(self.font, 9, "bold" if index == selected else "normal"), width=left-24)
            cv.create_line(left, yy+13, right, yy+13, fill=p["grid"])
            row_unit = 19/max(c.amplitude, 1e-9)
            row_y = yy+13-self.waves[index]*row_unit
            self.traces.append((xs, row_y, color, (index, yy+13, row_unit)))
            if self.reference.get():
                cv.create_line(*np.column_stack((xs, row_y)).ravel().tolist(), fill=p["line"], dash=(2, 4))
        # Curves are a bounded display reference, not extra acquired samples.
        fast = max(c.frequency for c in self.components)*self.duration > 400
        self.text(14, content_height-25, "频率过高，缩短时长可看清旋转与波形。" if fast else "同色编号对应同一个分量；上方圆链与输出共用零线、幅值比例。",
                  font=(self.font, 9), fill=p["muted"], width=w-28)
        self.set_progress(self.progress)

    def set_progress(self, progress):
        self.progress = max(0., min(1., float(progress)))
        if not self.components:
            return
        seconds = self.progress*self.duration
        angles = np.asarray([2*np.pi*c.frequency*seconds+np.deg2rad(c.phase) for c in self.components])
        amplitudes = np.asarray([c.amplitude for c in self.components])
        values = amplitudes*np.cos(angles)
        auxiliary = amplitudes*np.sin(angles)
        self.frame = {"time": seconds, "values": values, "sum": float(np.sum(values)),
                      "auxiliary": float(np.sum(auxiliary))}
        if not self.regions:
            return
        cv, p = self.canvas, self.colors
        cv.delete("motion")
        left, top, right, bottom = self.regions["output"]
        cx, zero, unit = self.regions["rotor"]
        xx, yy = cx, zero
        selected = int(self.selected.get())-1
        for i, (dx, dy, amplitude) in enumerate(zip(auxiliary, values, amplitudes)):
            r, color = amplitude*unit, self.color(i)
            if r >= 1:
                cv.create_oval(xx-r, yy-r, xx+r, yy+r, outline=color if i == selected else p["line"],
                               width=2 if i == selected else 1, tags=("motion", f"synthesis_circle_{i}"))
            nx, ny = xx+dx*unit, yy-dy*unit
            cv.create_line(xx, yy, nx, ny, fill=color, width=3 if i == selected else 1.5,
                           arrow="last" if r > 7 else "none", tags=("motion", f"synthesis_vector_{i}"))
            xx, yy = nx, ny
        px = left+self.progress*(right-left)
        cv.create_line(xx, yy, px, yy, fill=p["orange"], dash=(5, 3), width=2,
                       tags=("motion", "synthesis_projection"))
        cv.create_line(px, top, px, bottom, fill=p["orange"], dash=(3, 4), tags=("motion", "synthesis_cursor"))
        stop = int(self.progress*(len(self.times)-1))+1
        for xs, ys, color, row in self.traces:
            value = self.frame["sum"] if row is None else values[row[0]]
            end_y = zero-value*unit if row is None else row[1]-value*row[2]
            coords = np.column_stack((xs[:stop], ys[:stop])).ravel().tolist()+[px, end_y]
            cv.create_line(*coords, fill=color, width=2.5 if row is None else 1.8,
                           tags=("motion", "synthesis_output_trace" if row is None else f"synthesis_trace_{row[0]}"))
            cv.create_oval(px-4, end_y-4, px+4, end_y+4, fill=p["accent"], outline=color,
                           tags=("motion", "synthesis_output_point" if row is None else f"synthesis_point_{row[0]}"))
            if row is not None:
                cv.create_line(px, row[1]-23, px, row[1]+23, fill=p["orange"], dash=(3, 4), tags="motion")
                self.text(14, row[1]+4, f"当前值 = {value:+.4g}", fill=color, font=(self.font, 9), tags="motion")
        cv.create_oval(xx-4, yy-4, xx+4, yy+4, fill=p["accent"], outline=p["ink"], tags=("motion", "synthesis_endpoint"))
        # Explicitly state the truncation so a long sum cannot appear incomplete.
        terms = "  +  ".join(f"({value:+.3g})" for value in values[:3])
        if len(values) > 3:
            terms += f"  +  其余{len(values)-3}项({np.sum(values[3:]):+.3g})"
        self.text(14, bottom+28, f"t={seconds:.3f} s：{terms}  =  {self.frame['sum']:+.4g}",
                  font=(self.font, 10, "bold"), width=cv.winfo_width()-28, tags="motion")

    def drag(self, event):
        if "output" not in self.regions:
            return
        left, top, right, bottom = self.regions["output"]
        y = self.canvas.canvasy(event.y)
        if event.x >= left-8 and top <= y:
            self.seek(max(0., min(1., (event.x-left)/(right-left))))
