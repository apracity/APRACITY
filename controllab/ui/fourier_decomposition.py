"""Draw a record -> reference products -> additive reconstruction workflow.

All displayed curves are computed from the same sampled record. The circle
view explains synthesis separately; this view shows how coefficients arise.
"""
from __future__ import annotations

import math
import numpy as np


def _label(panel, x, y, text, **kwargs):
    panel._text(x, y, text, width=kwargs.pop("width", max(120, panel.canvas.winfo_width()-x-18)), **kwargs)


def _chart(panel, key, rect, title, series, value_range=None, average=None):
    left, top, right, bottom = rect
    _label(panel, left, top-26, title, font=(panel.font, 10, "bold"), width=right-left)
    if average is not None and value_range is None:
        # Signed product areas are measured against zero. A positive constant
        # (DC or pure Nyquist product) must not put that baseline off-canvas.
        values = np.asarray(series[0][1])
        lo = min(0., float(np.min(values)), float(average))
        hi = max(0., float(np.max(values)), float(average))
        span = max(hi-lo, max(abs(lo), abs(hi))*1e-3, 1e-12)
        value_range = (lo-span*.12, hi+span*.12)
    region = panel._plot(rect, series, value_range)
    if average is not None:
        # Signed area shows why products can cancel. Bounded to the same
        # min/max-decimated measured points as the curve, never new samples.
        indices, xs, _ = panel._cached_trace(series[0][1], region)
        values = np.asarray(series[0][1])[indices.astype(int)]
        lo, hi = region[-2:]
        zero = bottom-(0-lo)/(hi-lo)*(bottom-top)
        curve = panel.canvas.find_all()[-1]
        for clipped, color, pattern in ((np.maximum(values, 0), "green", "gray25"),
                                         (np.minimum(values, 0), "orange", "gray50")):
            yy = bottom-(clipped-lo)/(hi-lo)*(bottom-top)
            coords = [float(xs[0]), zero, *np.column_stack((xs, yy)).ravel().tolist(), float(xs[-1]), zero]
            polygon = panel.canvas.create_polygon(coords, fill=panel.colors[color], stipple=pattern, outline="",
                                                  tags=("product_area_"+key,))
            panel.canvas.tag_lower(polygon, curve)
        y = bottom-(average-lo)/(hi-lo)*(bottom-top)
        panel.canvas.create_line(left, y, right, y, fill=panel.colors["blue"], width=2, dash=(5, 3))
        panel.canvas.create_text(right-3, y-3, text=f"整段平均 {average:.5g}", anchor="se",
            fill=panel.colors["blue"], font=(panel.font, 9, "bold"))
    panel.regions[key] = region
    panel.regions["cursor_graphs"].append(key)
    # Chart scales differ between quantities (signal, unit references, products).
    # Label numerical bounds rather than imply a common units-per-pixel.
    for value, y in ((region[-1], top), (region[-2], bottom-12)):
        panel.canvas.create_text(left-4, y, text=f"{value:.3g}", anchor="ne",
            fill=panel.colors["muted"], font=(panel.font, 8))
    panel.cursor_values[key] = series[0][1]
    return region


def draw_decomposition(panel, width, height):
    c, s, p = panel.canvas, panel.spectrum, panel.probe
    panel.cursor_values = {}
    panel.regions["cursor_graphs"] = []
    panel.regions["frequency_hits"] = []
    h = max(height, panel.minimum_height())
    c.configure(scrollregion=(0, 0, width, h))
    c.create_rectangle(1, 1, width-1, h-1, fill=panel.colors["card"], outline=panel.colors["line"])
    if panel.stage.get() == 1:
        _draw_frequencies(panel, width, h)
    elif panel.stage.get() == 2:
        _draw_extraction(panel, width, h)
    else:
        _draw_sum(panel, width, h)


def _draw_frequencies(panel, w, h):
    s, c = panel.spectrum, panel.canvas
    n = len(s["signal"])
    _label(panel, 14, 12, f"① 先看这段记录：{n:,} 点，采样率 {s['sample_rate']:.5g} Hz，时长 {s['t'][-1]:.5g} s",
           font=(panel.font, 12, "bold"))
    _label(panel, 14, 42, "橙色虚线是输入；蓝色实线是已选频率相加的结果。下方每一项都由这段数据计算，点击一项看它怎么提取。")
    reference = "去均值输入" if panel.remove_mean.get() else "原始对照"
    _chart(panel, "steps_input", (60, 102, w-22, h*.47),
           f"{reference} / 当前累计 {len(panel.selected)} 项（不是单个频率）",
           [("blue", panel.reconstructed, False), ("orange", panel.display_signal, True)])
    _label(panel, 16, h*.47+27, "这段记录包含哪些频率？按波动能量排序，点击条形进入第 ② 步", font=(panel.font, 10, "bold"))
    _label(panel, 16, h*.47+51,
           f"频率格点间隔 {s['resolution']:.5g} Hz；有限记录的分解频率，不保证是独立物理振源。0 Hz 均值 {s['coeff'][0].real:.5g} 单独保留/去除。")
    energy_total = float(np.sum(panel.energy[1:]))
    if energy_total == 0:
        _label(panel, 28, h*.62, "本段只有 0 Hz 均值，无需分解非零频率；去均值后整段为 0。", font=(panel.font, 12, "bold"))
        return
    top, bottom = h*.47+86, h-50
    visible_rows = max(1, min(8, int((bottom-top)/24)))
    rows = list(map(int, panel.ranked_order[:visible_rows]))
    row_h = max(22, min(34, (bottom-top)/max(1, len(rows))))
    max_energy = float(panel.energy[rows[0]]) if rows else 0.
    bar_left, bar_right = max(190., w*.24), w-175.
    for rank, k in enumerate(rows):
        y = top+rank*row_h
        color = "purple" if k == panel.index else "blue" if k in panel.selected else "raw"
        c.create_rectangle(12, y-2, w-12, y+row_h-2, fill=panel.colors["field"] if k == panel.index else panel.colors["card"], outline="")
        _label(panel, 20, y+2, f"{rank+1:02d}  {s['frequency'][k]:.5g} Hz", width=bar_left-25)
        length = (bar_right-bar_left)*float(panel.energy[k])/max_energy if max_energy else 0.
        c.create_rectangle(bar_left, y+4, bar_left+max(1, length), y+row_h-7,
                           fill=panel.colors[color], outline="")
        share = float(panel.energy[k])/energy_total if energy_total else 0.
        _label(panel, bar_right+12, y+2, f"A={s['amplitude'][k]:.4g} · {share:.1%}", width=160)
        panel.regions["frequency_hits"].append((k, 12, y-2, w-12, y+row_h-2))
    _label(panel, 14, h-30, f"显示能量最大的前 {len(rows)} 项；点击一项频率看提取过程，或点上方“下一步”。", font=(panel.font, 10, "bold"))


def _draw_extraction(panel, w, h):
    p, s = panel.probe, panel.spectrum
    _label(panel, 14, 12, f"② 怎样从记录中取出 {p['frequency']:.6g} Hz？", font=(panel.font, 12, "bold"))
    _label(panel, 14, 40, "数据逐点乘参考波：浅绿的正贡献与浅橙的负贡献互相抵消；剩下的有符号平均，就是这个频率的权重来源。")
    gap, left, right = 42., 60., w-22.
    mid = (left+right)/2
    _chart(panel, "steps_source", (left, 108., right, h*.26),
           "同一段输入（橙色）：下面逐点乘以两条参考波",
           [("orange", panel.display_signal, False)])
    row1_top, row1_bottom = h*.34, h*.46
    row2_top, row2_bottom = h*.55, h*.70
    _chart(panel, "steps_cos", (left, row1_top, mid-gap/2, row1_bottom),
           "参考 1：cos（无单位）", [("green", p["reference_cos"], False)], (-1.2, 1.2))
    _chart(panel, "steps_sin", (mid+gap/2, row1_top, right, row1_bottom),
           "参考 2：sin（无单位）", [("purple", p["reference_sin"], False)], (-1.2, 1.2))
    _chart(panel, "steps_product_cos", (left, row2_top, mid-gap/2, row2_bottom),
           "输入 × cos → 正负抵消后求平均", [("green", p["product_cos"], False)], average=float(p["coefficient"].real))
    _chart(panel, "steps_product_sin", (mid+gap/2, row2_top, right, row2_bottom),
           "输入 × sin → 正负抵消后求平均", [("purple", p["product_sin"], False)], average=float(-p["coefficient"].imag))
    mean_cos, mean_sin = float(p["coefficient"].real), float(-p["coefficient"].imag)
    factor, a, b = p["factor"], p["cosine_weight"], p["sine_weight"]
    _label(panel, 14, row2_bottom+14,
           f"整段平均：cos 路 {mean_cos:.6g}，sin 路 {mean_sin:.6g}  →  a={factor}×{mean_cos:.5g}={a:.6g}，b={factor}×{mean_sin:.5g}={b:.6g}")
    weak = p["amplitude"] <= max(float(np.max(abs(p["signal"]))) * 1e-12, 1e-300)
    phase = "幅值近 0，相位无可靠意义" if weak else f"相位 atan2(−b,a)={math.degrees(p['phase']):.4g}°"
    if p["factor"] == 1 and not weak:
        phase = ("0 Hz 的正负由常数值决定" if panel.index == 0 else
                 "边界只确定采样分量正负，不能恢复采样前连续相位")
    _label(panel, 14, row2_bottom+36,
           f"所以这一项 = {a:.5g}·cos + ({b:.5g})·sin；幅值 √(a²+b²)={p['amplitude']:.6g}，{phase}",
           font=(panel.font, 10, "bold"))
    _chart(panel, "steps_component", (left, row2_bottom+104, right, h-30),
           "取出的这一项（只是一部分）→ 第 ③ 步加入重建；旋转圆投影可在上方视图选择",
           [("purple", p["wave"], False)])
    panel.regions["product_note_y"] = row1_bottom+10
    if p["factor"] == 1:
        _label(panel, 14, 65, "当前为 0 Hz 或偶数点奈奎斯特边界，只有一份采样分量，系数不乘 2。")
    else:
        _label(panel, 14, 65, "普通非零频率：正、负频率共轭成对，实信号的 cos/sin 权重采用平均值 × 2。")


def _draw_sum(panel, w, h):
    p = panel.probe
    count = len(panel.selected)
    _label(panel, 14, 12, "③ 把分量逐项加回去，看看还差什么", font=(panel.font, 12, "bold"))
    _label(panel, 14, 40,
           f"已选 {count}/{len(panel.ranked_order)} 项 · 波动能量 {panel.explained_energy:.2%} · 残差 RMS {panel.rms:.6g}。点“+ 下一项”比较；“全部还原”应与本段采样重合。")
    left, right, gap = 60., w-22., 42.
    middle = (left+right)/2
    r_top, r_bottom = 112., h*.32
    _chart(panel, "steps_previous", (left, r_top, middle-gap/2, r_bottom),
           "累计中除去当前项的部分（含均值设置）", [("blue", panel.previous_sum, False)])
    added = panel.index in panel.selected and panel.index != 0
    _chart(panel, "steps_added", (middle+gap/2, r_top, right, r_bottom),
           f"+ 当前已加入项 {p['frequency']:.5g} Hz" if added else "当前观察项未加入，本次加数为 0",
           [("purple", panel.change_wave, False)])
    _label(panel, 14, r_bottom+14, "上面两条逐点相加 ↓ 得到下面蓝线；橙色虚线始终是同一段输入。", font=(panel.font, 10, "bold"))
    empty = "均值已去除，0 项输出为 0" if panel.remove_mean.get() else "只有均值，直线是预期结果"
    _chart(panel, "steps_reconstructed", (left, r_bottom+82, right, h*.72),
           f"= 重建：{empty if not count else '累计 '+str(count)+' 个频率分量'}",
           [("blue", panel.reconstructed, False), ("orange", panel.display_signal, True)])
    _chart(panel, "steps_residual", (left, h*.72+65, right, h-34),
           "剩余 = 输入 − 当前重建（量程独立；小残差不代表去噪更准）",
           [("orange", panel.residual, False)])
    panel.regions["sum_note_y"] = h-24


def draw_decomposition_cursor(panel, i):
    panel.canvas.delete("moving")
    p, c = panel.probe, panel.canvas
    n = len(panel.spectrum["signal"])
    for key in panel.regions.get("cursor_graphs", []):
        left, top, right, bottom, lo, hi = panel.regions[key]
        x = left+i/(n-1)*(right-left)
        value = panel.cursor_values[key][i]
        y = bottom-(value-lo)/(hi-lo)*(bottom-top)
        c.create_line(x, top, x, bottom, fill=panel.colors["ink"], dash=(3, 3), tags="moving")
        c.create_oval(x-4, y-4, x+4, y+4, fill=panel.colors["accent"], outline=panel.colors["ink"], tags="moving")
    if panel.stage.get() == 2:
        message = (f"此刻输入 {p['signal'][i]:.5g} × cos {p['reference_cos'][i]:.4g} = {p['product_cos'][i]:.5g}；"
                   f"× sin {p['reference_sin'][i]:.4g} = {p['product_sin'][i]:.5g}。"
                   f"前 {i+1} 点平均：{p['prefix_cos'][i]:.5g} / {p['prefix_sin'][i]:.5g}（未满整段时不是最终系数）")
        c.create_text(14, panel.regions["product_note_y"], text=message, anchor="nw", width=c.winfo_width()-28,
                      fill=panel.colors["ink"], font=(panel.font, 9), tags="moving")
    elif panel.stage.get() == 3:
        c.create_text(14, panel.regions["sum_note_y"], anchor="nw", width=c.winfo_width()-28,
            text=f"同一时刻：{panel.previous_sum[i]:.6g} + ({panel.change_wave[i]:.6g}) = {panel.reconstructed[i]:.6g}；输入 {panel.display_signal[i]:.6g}，剩余 {panel.residual[i]:.6g}",
            fill=panel.colors["blue"], font=(panel.font, 9), tags="moving")
