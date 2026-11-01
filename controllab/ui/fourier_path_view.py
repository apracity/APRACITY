"""Annotated complex Fourier circles, sharing one fixed camera with the trace."""
from __future__ import annotations

import numpy as np

from controllab.core.fourier_lab import path_vectors


def draw_path_view(lab):
    """Render the applied path and call ``select_path_circle`` on a circle click.

    Indices in the canvas tags and selection callback are zero based and refer
    to the amplitude-sorted circle chain, rather than FFT bin numbers.
    """
    canvas, spectrum = lab.path_canvas, lab.path_spec
    if spectrum is None or not hasattr(lab, "path_curve") or getattr(lab, "draw_mode", False):
        return
    width, height = canvas.winfo_width(), canvas.winfo_height()
    if width < 80 or height < 100:
        return
    canvas.delete("all")
    if not getattr(lab, "_path_circle_binding", None):
        def select_circle(event):
            if getattr(lab, "draw_mode", False):
                return
            callback = getattr(lab, "select_path_circle", None)
            items = canvas.find_withtag("current")
            if callback is None or not items:
                return
            for tag in canvas.gettags(items[-1]):
                if tag.startswith("path_pick_"):
                    callback(int(tag.removeprefix("path_pick_")))
                    return
        # One binding for the lifetime of the canvas; rebinding every frame
        # would retain thousands of Tcl callbacks during a long animation.
        lab._path_circle_binding = canvas.bind("<Button-1>", select_circle, add="+")
    colors, font, count = lab.colors, lab.font, lab.path_count
    progress = max(0., min(1., float(lab.phase)))
    selected_var = getattr(lab, "path_selected", None)
    selected = min(max(0, int(selected_var.get())), max(0, count-1)) if selected_var else 0
    target_var = getattr(lab, "path_show_target", None)
    show_target = target_var.get() if target_var is not None else True
    indices = spectrum["order"][:count]
    vectors = path_vectors(spectrum, count, progress)
    middle = spectrum["coeff"][0]
    chain = np.r_[middle, middle+np.cumsum(vectors)]

    def text(x, y, value, **kwargs):
        canvas.create_text(x, y, anchor="nw", text=value, fill=kwargs.pop("fill", colors["ink"]),
                           font=kwargs.pop("font", (font, 10)), **kwargs)

    footer = 24 if width >= 520 else 38
    text(14, 10, f"圆链相加 → 笔尖描边   ·   进度 {progress*100:.1f}%",
         font=(font, 10, "bold"), width=width-28)
    text(14, 35, "半径 = 幅值；频率 = 一遍转几圈。正数逆时针，负数顺时针。",
         fill=colors["muted"], font=(font, 9), width=width-28)
    if count:
        k = int(indices[selected])
        coefficient = spectrum["coeff"][k]
        frequency, amplitude = int(spectrum["frequency"][k]), float(abs(coefficient))
        initial = float(np.rad2deg(np.angle(coefficient)))
        angle = (initial+360*frequency*progress) % 360
        phase_note = f"初相位 {initial:.1f}° · 当前角 {angle:.1f}°" if amplitude > 1e-12 else "幅值近零，相位无意义"
        text(14, 62,
             f"#{selected+1} · f = {frequency:+d} 圈/周期 · 半径 {amplitude:.4g} · {phase_note}",
             fill=colors["purple"], font=(font, 10, "bold"), width=width-28, tags="path_inspector")
    else:
        text(14, 62, "0 个旋转圆：只剩直流位置，笔尖保持静止。",
             fill=colors["purple"], width=width-28, tags="path_inspector")
    # Leave the plot as much height as possible, while allowing actual font
    # metrics to expand a wrapped parameter line on a smaller canvas.
    header = max(96, canvas.bbox("path_inspector")[3]+16)
    canvas.create_line(12, header-8, width-12, header-8, fill=colors["line"])
    available = height-header-footer
    if available < 20:
        return

    # The sum of radii bounds every possible circle and intermediate endpoint.
    # Coefficients, not the changing circle positions, fix the camera for playback.
    radius = max(float(np.max(abs(spectrum["points"]-middle))), float(np.sum(abs(vectors))), .1)
    scale = max(1., min(width-54, available-32))/(2*radius)
    center = (width/2-middle.real*scale, header+available/2+middle.imag*scale)

    def xy(z):
        return center[0]+float(np.real(z))*scale, center[1]-float(np.imag(z))*scale

    def line(points, **kwargs):
        points = np.asarray(points)
        if len(points) > 1:
            coords = np.column_stack((center[0]+points.real*scale,
                                      center[1]-points.imag*scale)).ravel().tolist()
            canvas.create_line(*coords, **kwargs)

    if show_target:
        line(np.r_[spectrum["points"], spectrum["points"][0]],
             fill=colors["raw"], width=1.5, dash=(5, 4), tags="path_reference")
    line(lab.path_curve, fill=colors["grid"], width=2, tags="path_full_curve")
    samples = max(1, len(lab.path_curve)-1)
    stop = min(samples+1, int(progress*samples)+1)
    # Include the exact rotating endpoint so the pen never floats off its trail.
    trace = np.r_[lab.path_curve[:stop], chain[-1]]
    line(trace, fill=colors["blue"], width=3, tags="path_trace")

    for i, (start, vector) in enumerate(zip(chain[:-1], vectors)):
        x, y = xy(start)
        end_x, end_y = xy(start+vector)
        pixel_radius = abs(vector)*scale
        active = i == selected
        color = colors["purple"] if active else colors["ink"]
        circle_tag, vector_tag = f"path_circle_{i}", f"path_vector_{i}"
        pick_tag = f"path_pick_{i}"
        if pixel_radius >= 1:
            canvas.create_oval(x-pixel_radius, y-pixel_radius, x+pixel_radius, y+pixel_radius,
                               outline=colors["purple"] if active else colors["line"],
                               width=2 if active else 1,
                               tags=("path_circle", circle_tag, pick_tag, "path_selected" if active else "path_other"))
        canvas.create_line(x, y, end_x, end_y, fill=color, width=2.5 if active else 1.5,
                           arrow="last" if pixel_radius >= 12 else "none", arrowshape=(7, 9, 3),
                           tags=("path_vector", vector_tag, pick_tag, "path_selected" if active else "path_other"))
        # Tiny circles still take part in the sum; avoid a heap of unreadable labels.
        if pixel_radius >= 18 or active:
            label_tag = f"path_number_{i}"
            label_x = max(8, min(width-36, (x+end_x)/2+5))
            label_y = max(header+20, min(height-footer-4, (y+end_y)/2-16))
            canvas.create_text(label_x, label_y, text=f"#{i+1}", anchor="sw", fill=color,
                               font=(font, 9, "bold" if active else "normal"),
                               tags=("path_number", label_tag, pick_tag))
    origin_x, origin_y = xy(middle)
    canvas.create_rectangle(origin_x-3, origin_y-3, origin_x+3, origin_y+3,
                            fill=colors["ink"], outline="", tags="path_origin")
    tip_x, tip_y = xy(chain[-1])
    canvas.create_oval(tip_x-5, tip_y-5, tip_x+5, tip_y+5,
                       fill=colors["accent"], outline=colors["ink"], width=1.5, tags="path_tip")
    text(14, height-footer+2,
         "蓝线：已画  ·  浅线：完整重建  ·  黄点：笔尖  ·  点击圆/箭头看参数",
         fill=colors["muted"], font=(font, 9), width=width-28, tags="path_legend")
