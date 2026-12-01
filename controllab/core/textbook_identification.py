"""Motor models and direct measurements for Control Theory Guide §3.4 and §4.7."""

from __future__ import annotations

import math

import numpy as np
from scipy.signal import find_peaks, step

from controllab.core.control_core import advance, open_loop_step_levels, step_crossing
from controllab.core.model_identification import IdentificationResult, _data, _sampling, _scores
from controllab.core.model_selection import _Budget, _BudgetExceeded, _recommend, replay_model


def identify_textbook_step(t, u, y, method, cancel_event=None):
    """Read one isolated open-loop step using the guide's time-domain formulas."""
    onset, delta_u, initial, delta_y = open_loop_step_levels(u, y)
    elapsed = float(t[onset])
    gain = delta_y / delta_u
    offset = initial - gain * float(u[0])
    dt, uniform = _sampling(t)
    note = []
    features = {"step_start_s": elapsed, "input_step": delta_u, "output_initial": initial,
                "output_final": initial + delta_y}
    if method == "step_63":
        tau = step_crossing(t, y, onset, initial, delta_y, -math.expm1(-1))
        wn = zeta = None
        a = math.exp(-dt / tau)
        b, intercept = gain * (1 - a), offset * (1 - a)
        kind = "first"
        features.update(landmark_t_s=elapsed + tau,
                        landmark_y=initial - math.expm1(-1)*delta_y,
                        landmark_label="63.2% 交点")
        note.append(f"PDF §4.7.1 一阶阶跃。K = Δy/Δu = {gain:.5g}；τ = t₆₃.₂ − t₀ = {tau:.5g} s。先取 L = 0。")
    else:
        progress = (y - initial) / delta_y
        prominence = max(.01, float(4*np.std(progress[:onset])))
        peaks, _ = find_peaks(progress[onset:], height=1 + prominence, prominence=prominence)
        if not len(peaks):
            raise ValueError("记录没有可分辨的超调首峰。请先试一阶 63.2% 法，或用多次激励做模型比较。")
        peak = onset + int(peaks[0])
        overshoot = float(progress[peak] - 1)
        if not 0 < overshoot < 1 or peak - onset < 3:
            raise ValueError("峰值法需要 0～100% 的清晰超调，且从阶跃到首峰至少有三个采样间隔。")
        tp = float(t[peak] - elapsed)
        decay = -math.log(overshoot)
        zeta = decay / math.hypot(math.pi, decay)
        wn = math.pi / (tp * math.sqrt(1 - zeta**2))
        tau, kind = None, "second"
        a = b = intercept = 0.
        features.update(overshoot_percent=100*overshoot, peak_time_s=tp,
                        landmark_t_s=float(t[peak]), landmark_y=float(y[peak]), landmark_label="响应首峰")
        note.append(f"PDF §4.7.1 二阶首峰。K = Δy/Δu = {gain:.5g}，超调 {100*overshoot:.3g}%，"
                    f"tₚ = {tp:.5g} s，ζ = {zeta:.5g}，ωₙ = {wn:.5g} rad/s。")
    result = IdentificationResult(kind, gain, tau, 0., offset, a, b, intercept, [], [],
                                  {}, "", False, wn=wn, zeta=zeta, initial_output=initial)
    result.fit_y = replay_model(t, u, result)
    replay_rmse, replay_r2 = _scores(y, result.fit_y)
    peak_error = float(np.max(np.abs(y - result.fit_y))) / abs(delta_y)
    stats = dict(features, method=method, model_kind=kind, stable=True, positive_gain=gain > 0,
                 mapping_valid=gain > 0, delay_samples=0, discrete_steady_gain=gain,
                 sample_count=len(t), dt=dt, uniform_sampling=uniform, warmup_samples=1,
                 replay_rmse=replay_rmse, replay_r2=replay_r2, peak_error_percent=100*peak_error,
                 quality_good=replay_rmse <= .05*abs(delta_y) and peak_error <= .2,
                 parameters_fit_on_validation=True, validation_used_for_selection=False,
                 independent_validation=False, rejection_reasons=[])
    result.stats = stats
    if gain <= 0:
        stats["rejection_reasons"].append("检测到负增益；请在确认符号和单位后再进入正增益控制模板。")
    if not stats["quality_good"]:
        stats["rejection_reasons"].append("回放 RMSE 超过阶跃输出变化量的 5%，或最大误差超过 20%。请核对可见时延和对象阶次。")
    if not stats["rejection_reasons"]:
        try:
            result.recommended_config, context = _recommend(result, _Budget(cancel_event))
        except _BudgetExceeded:
            context = "控制候选检查超过计算预算。"
        if result.recommended_config:
            note.append(context)
        else:
            stats["rejection_reasons"].append(context)
    result.transferable = not bool(stats["rejection_reasons"])
    note.append(f"同输入回放：整段 RMSE {replay_rmse:.5g}，最大误差为阶跃输出变化量的 {100*peak_error:.3g}%。"
                "另采一组记录做独立复验。")
    if method == "step_63":
        note.append("若出现明显超调，可用二阶首峰法；若起步明显滞后，可用一阶带时延法。"
                    "无清晰首峰的二阶对象可用多次激励比较。")
    result.explanation = "\n".join(note)
    return result


def measured_bode(t, u, y, tone_hz=None):
    """Estimate G from synchronous applied input and output, in Hz."""
    t, u, y = _data(t, u, y)
    dt, uniform = _sampling(t)
    if tone_hz is None:
        if not uniform:
            raise ValueError("扫频 FFT 需要等间隔的 t/u/y；请重采样后再计算。")
        frequencies = np.fft.rfftfreq(len(t), dt)
        input_fft = np.fft.rfft(u - np.mean(u))
        output_fft = np.fft.rfft(y - np.mean(y))
        excited = np.abs(input_fft)
        threshold = .02 * float(np.max(excited[1:]))
        selected = (frequencies > 0) & (frequencies < .5/dt) & (excited > 0) & (excited >= threshold)
        frequencies = frequencies[selected]
        if len(frequencies) < 2:
            raise ValueError("有效激励频点不足。请使用扫频记录，或改用稳态正弦频点。")
        response = output_fft[selected] / input_fft[selected]
        unwrapped = np.unwrap(np.angle(response))
        note = "扫频 FFT：对 u/y 去均值后取 Y/U；保留输入谱幅达到最强频点 2% 的频段。有限记录会有泄漏。"
    else:
        if not math.isfinite(tone_hz) or not 0 < tone_hz < .5/dt:
            raise ValueError("正弦频率须大于零且低于奈奎斯特频率。")
        if (t[-1] - t[0] + dt) * tone_hz < 3 - 1e-9:
            raise ValueError("请截取暂态消失后至少三个周期的稳态 u/y。")
        angle = 2 * math.pi * tone_hz * (t - t[0])
        design = np.column_stack([np.cos(angle), np.sin(angle), np.ones(len(t))])
        data = np.column_stack([u, y])
        coefficients, _, rank, _ = np.linalg.lstsq(design, data, rcond=None)
        phasors = coefficients[0] - 1j*coefficients[1]
        if rank != 3 or abs(phasors[0]) < .02*np.ptp(u):
            raise ValueError("当前 u 在所填频率的正弦成分不足，请核对频率和稳态区间。")
        frequencies = np.array([tone_hz])
        response = np.array([phasors[1] / phasors[0]])
        unwrapped = np.angle(response)
        residual = np.sqrt(np.mean((u - design @ coefficients[:, 0])**2))
        note = f"稳态正弦 {tone_hz:.5g} Hz，实测输入幅值 {abs(phasors[0]):.5g}，正弦拟合残差 RMS {residual:.4g}。"
    amplitude = np.abs(response)
    if not np.all(np.isfinite(amplitude)):
        raise ValueError("频响结果超出有限数值范围，请检查输入激励和信号量纲。")
    return dict(frequency=frequencies, amplitude=amplitude, gain_db=20*np.log10(np.maximum(amplitude, 1e-15)),
                phase_deg=np.rad2deg(unwrapped), note=note)


def motor_response(resistance, inductance, back_emf, torque_constant, inertia, friction, voltage):
    """Compare the DC motor's two-state model with its L≈0 approximation."""
    values = tuple(float(value) for value in
                   (resistance, inductance, back_emf, torque_constant, inertia, friction, voltage))
    r, l, ke, kt, j, b, u = values
    if not all(map(math.isfinite, values)) or min(r,l,ke,kt,j) <= 0 or b < 0:
        raise ValueError("R、L、Kₑ、Kₜ、J 应为正，黏性摩擦 b 应为非负，电压应为有限值。")
    dc = b*r+kt*ke
    denominator = (j*l, j*r+b*l, dc)
    if any(not math.isfinite(value) or value <= 0 for value in denominator):
        raise ValueError("模型系数超出有效数值范围，请核对单位。")
    gain, mechanical_tau, electrical_tau = kt/dc, j*r/dc, l/r
    a = np.array([[-r/l, -ke/l], [kt/j, -b/j]])
    b_matrix, c, d = np.array([[1/l], [0.]]), np.array([[0., 1.]]), np.zeros((1,1))
    if not np.all(np.isfinite(a)) or not np.all(np.isfinite(b_matrix)):
        raise ValueError("状态空间系数超出有效数值范围，请核对单位。")
    slow_pole = float(np.max(np.linalg.eigvals(a).real))
    if slow_pole >= 0:
        raise ValueError("当前参数无法分辨稳定极点。")
    duration = 5*max(-1/slow_pole, mechanical_tau)
    if not math.isfinite(duration) or not math.isfinite(u*gain):
        raise ValueError("响应时间或输出超出有效数值范围，请核对单位。")
    t = np.linspace(0., duration, 501)
    _, full = step((a, b_matrix, c, d), T=t)
    full, approximation = u*full, -u*gain*np.expm1(-t/mechanical_tau)
    if not np.all(np.isfinite(full)) or not np.all(np.isfinite(approximation)):
        raise ValueError("响应超出有效数值范围，请核对单位。")
    return dict(t=t, full=full, approximation=approximation,
                a=a, b=b_matrix, gain=gain, mechanical_tau=mechanical_tau,
                electrical_tau=electrical_tau, denominator=denominator)


def step_demo(method):
    """A repeatable simulated record with a pre-step plateau and a settled tail."""
    dt = .01
    t = [i*dt for i in range(901)]
    u = [.25 if i < 100 else 1.05 for i in range(len(t))]
    kind = "second" if method == "step_peak" else "first"
    delay = 8 if method == "step" else 0
    initial, rate = .2 + 1.4*u[0], 0.
    y = [initial]
    for k in range(len(t)-1):
        value, rate = advance(kind, y[-1]-.2, rate, u[max(0, k-delay)], dt, 1.4, .48, 5., .3)
        y.append(value+.2)
    return dict(t=t, u=u, signal=y, raw_signal=y, name="教材开环阶跃（模拟数据）")


def sweep_demo():
    """Simulated first-order response under a linear swept sine and settling tail."""
    from controllab.core.experiment_design import excitation_plan

    preview = excitation_plan("chirp", duration=18., dt=.005, f_start=.25, f_end=5.)
    swept = preview["u"].tolist()
    u = swept + [0.]*800
    dt = preview["dt"]
    t = [i*dt for i in range(len(u))]
    y = [0.]
    for command in u[:-1]:
        value, _ = advance("first", y[-1], 0., command, dt, 1.4, .25, 5., .3)
        y.append(value)
    return dict(t=t, u=u, signal=y, raw_signal=y, name="教材扫频（模拟数据）")
