"""Conservative comparison of the four physical models used by the simulator.

Shape parameters are fitted on the first 70% by bounded variable projection:
exact ZOH forced/homogeneous responses form a small linear least-squares
problem for gain, output origin and initial state. The last 30% select the
integer delay and model by free-run error plus a stated complexity penalty.
There is no state reset at that boundary and no refit with validation outputs.

APIs verified against installed SciPy 1.11.4 and primary documentation:
https://docs.scipy.org/doc/scipy/reference/generated/scipy.optimize.least_squares.html
https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.cont2discrete.html
https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.lfilter.html
The analytical ZOH used here is control_core.advance, independently checked
against matrix exponentials in test_model_selection.py.
"""
from __future__ import annotations

import math
import time
from dataclasses import asdict

import numpy as np
from scipy.optimize import least_squares
from scipy.signal import lfilter

from controllab.core.control_core import Config, MODELS, SimulationCancelled, advance, metrics, simulate
from controllab.core.model_identification import IdentificationResult, _data, _sampling, _scores


AUTO_MAX_SAMPLES = 5000
AUTO_MAX_NFEV = 38
AUTO_BUDGET_SECONDS = 25.0
_COMPLEXITY = {"first": 5, "second": 7, "position": 5, "double": 4}


class _BudgetExceeded(Exception):
    pass


class _Budget:
    def __init__(self, cancel_event):
        self.cancel_event = cancel_event
        self.started = time.monotonic()
        self.deadline = self.started + AUTO_BUDGET_SECONDS

    def check(self):
        if self.cancel_event is not None and self.cancel_event.is_set():
            raise SimulationCancelled()
        if time.monotonic() > self.deadline:
            raise _BudgetExceeded()


def _matrices(kind, shape, dt):
    tau = math.exp(float(shape[0])) if kind in ("first", "position") else 1.0
    wn = math.exp(float(shape[0])) if kind == "second" else 1.0
    zeta = float(shape[1]) if kind == "second" else 1.0
    y0, v0 = advance(kind, 1.0, 0.0, 0.0, dt, 1.0, tau, wn, zeta)
    if kind == "first":
        b0, _ = advance(kind, 0.0, 0.0, 1.0, dt, 1.0, tau, wn, zeta)
        return np.array([[y0]]), np.array([b0])
    y1, v1 = advance(kind, 0.0, 1.0, 0.0, dt, 1.0, tau, wn, zeta)
    b0, b1 = advance(kind, 0.0, 0.0, 1.0, dt, 1.0, tau, wn, zeta)
    return np.array([[y0, y1], [v0, v1]]), np.array([b0, b1])


def _basis(kind, shape, dt, inputs, delay):
    """Columns are [unit forced response, constant, initial y, initial v]."""
    count = len(inputs)
    delayed = inputs[np.maximum(0, np.arange(count)-delay)]
    a, b = _matrices(kind, shape, dt)
    if kind == "first":
        forced = lfilter([0.0, b[0]], [1.0, -a[0, 0]], delayed)
        return np.column_stack((forced, np.ones(count), a[0, 0] ** np.arange(count)))
    tr, det = float(np.trace(a)), float(np.linalg.det(a))
    denominator = [1.0, -tr, det]
    forced = lfilter([0.0, b[0], a[0, 1]*b[1]-a[1, 1]*b[0]], denominator, delayed)
    impulse = np.zeros(count)
    impulse[0] = 1.0
    if kind == "second":
        hy = lfilter([1.0, -a[1, 1]], denominator, impulse)
        hv = lfilter([0.0, a[0, 1]], denominator, impulse)
        return np.column_stack((forced, np.ones(count), hy, hv))
    if kind == "position":
        tau = math.exp(float(shape[0]))
        hv = -tau*np.expm1(-np.arange(count)*dt/tau)
    else:
        hv = np.arange(count)*dt
    return np.column_stack((forced, np.ones(count), hv))


def _project(basis, outputs):
    """Scaled ordinary L2 projection. The constant is always column one."""
    if not np.all(np.isfinite(basis)):
        raise ValueError("候选模型数值不稳定。")
    center = np.mean(basis, axis=0)
    center[1] = 0.0
    centered = basis-center
    scales = np.max(np.abs(centered), axis=0)
    if np.any(scales <= 1e-14):
        raise ValueError("候选模型回归列缺少独立变化。")
    origin = float(np.mean(outputs))
    yscale = max(float(np.max(np.abs(outputs-origin))), 1e-12)
    design = centered/scales
    theta, _, rank, singular = np.linalg.lstsq(design, (outputs-origin)/yscale, rcond=None)
    condition = float(singular[0]/singular[-1]) if singular[-1] else math.inf
    if rank != basis.shape[1] or not math.isfinite(condition) or condition > 1e9:
        raise ValueError("候选模型回归列相关性过高，当前记录不能分离参数与初始状态。")
    coeff = theta*yscale/scales
    coeff[1] += origin-float(np.dot(center, coeff))
    fitted = basis @ coeff
    if not np.all(np.isfinite(fitted)):
        raise ValueError("候选模型回放超出有限数值范围。")
    return coeff, fitted, condition


def _pole_seed(inputs, outputs, dt, delay):
    # This recurrence only seeds the physical optimization. It is never used
    # as the final model, and its coefficients use training samples only.
    k = np.arange(1, len(outputs)-1)
    columns = np.column_stack((outputs[k], outputs[k-1],
                               inputs[np.maximum(0, k-delay)], inputs[np.maximum(0, k-1-delay)]))
    means = np.mean(columns, axis=0)
    scale = np.max(np.abs(columns-means), axis=0)
    if np.any(scale <= 1e-12):
        return None
    target = outputs[k+1]
    norm = max(float(np.ptp(target)), 1e-12)
    design = np.column_stack(((columns-means)/scale, np.ones(len(k))))
    coeff = np.linalg.lstsq(design, (target-np.mean(target))/norm, rcond=None)[0][:4]*norm/scale
    poles = np.roots([1.0, -coeff[0], -coeff[1]])
    if np.any(np.abs(poles) < 1e-10) or np.any(np.abs(poles) > 1.01):
        return None
    return poles


def _bounds(kind, dt, duration):
    if kind in ("first", "position"):
        return np.array([math.log(max(0.0001, dt*0.1))]), np.array([math.log(100.0)])
    if kind == "second":
        return np.array([math.log(0.01), 0.0]), np.array([math.log(min(100.0, 0.8*math.pi/dt)), 5.0])
    return np.empty(0), np.empty(0)


def _seeds(kind, dt, duration, inputs, outputs, delay, previous):
    if kind == "double":
        return [np.empty(0)]
    lo, hi = _bounds(kind, dt, duration)
    seeds = []
    poles = _pole_seed(inputs, outputs, dt, delay)
    if poles is not None:
        if kind == "second":
            continuous = np.log(poles.astype(complex))/dt
            product = continuous[0]*continuous[1]
            if abs(product.imag) < 1e-6 and product.real > 0:
                wn = math.sqrt(product.real)
                zeta = float(-(continuous[0]+continuous[1]).real/(2*wn))
                seeds.append(np.array([math.log(wn), zeta]))
        else:
            real = [float(p.real) for p in poles if abs(p.imag) < 1e-7 and 0 < p.real < 0.999999]
            if real:
                tau = -dt/math.log(min(real))
                seeds.append(np.array([math.log(tau)]))
    if previous is not None:
        seeds.append(np.array(previous))
    if kind == "second":
        seeds.extend((np.array([math.log(4.0), 0.5]), np.array([math.log(max(0.1, 4/duration)), 0.8])))
    else:
        seeds.extend((np.array([math.log(min(1.0, max(dt, duration/15)))]),))
    unique = []
    for seed in seeds:
        clipped = np.minimum(hi-1e-8, np.maximum(lo+1e-8, seed))
        if not any(np.linalg.norm(clipped-other) < 1e-3 for other in unique):
            unique.append(clipped)
    # The seeded recurrence and neighboring delay solutions normally agree;
    # keep at most three starts so a weak record cannot trigger unbounded work.
    return unique[:3]


def _fit_delay(kind, dt, inputs, outputs, train_end, delay, previous, budget):
    train_u, train_y = inputs[:train_end], outputs[:train_end]
    duration = dt*(train_end-1)
    lo, hi = _bounds(kind, dt, duration)
    normalizer = max(float(np.std(train_y)), 1e-12)
    best = None
    evaluations = 0
    for seed in _seeds(kind, dt, duration, train_u, train_y, delay, previous):
        budget.check()
        try:
            def residual(shape):
                nonlocal evaluations
                budget.check()
                evaluations += 1
                design = _basis(kind, shape, dt, train_u, delay)
                _, prediction, _ = _project(design, train_y)
                return (prediction-train_y)/normalizer
            if len(seed):
                optimized = least_squares(residual, seed, bounds=(lo, hi), loss="linear",
                                          max_nfev=AUTO_MAX_NFEV, ftol=1e-8, xtol=1e-8, gtol=1e-8)
                shape = optimized.x
            else:
                shape = seed
                residual(shape)
            coeff, fitted_train, condition = _project(_basis(kind, shape, dt, train_u, delay), train_y)
            error = float(np.mean(((fitted_train-train_y)/normalizer)**2))
            if best is None or error < best[0]:
                information = None
                if len(seed):
                    singular_shape = np.linalg.svd(optimized.jac, compute_uv=False)
                    information = float(singular_shape[-1]/math.sqrt(len(train_y)))
                best = (error, shape, coeff, condition, information)
        except (ValueError, np.linalg.LinAlgError, FloatingPointError):
            continue
    if best is None:
        raise ValueError("该模板的有限搜索未找到可辨识参数。")
    _, shape, coeff, condition, information = best
    fitted = _basis(kind, shape, dt, inputs, delay) @ coeff
    train_rmse, train_r2 = _scores(outputs[:train_end], fitted[:train_end])
    val_rmse, val_r2 = _scores(outputs[train_end:], fitted[train_end:])
    scale = max(float(np.std(outputs[train_end:])), 0.05*float(np.ptp(train_y)), 1e-12)
    normalized = val_rmse/scale
    at_bound = bool(len(shape) and np.any(np.minimum(shape-lo, hi-shape) < 1e-4))
    gain = float(coeff[0])
    tau = math.exp(float(shape[0])) if kind in ("first", "position") else None
    wn = math.exp(float(shape[0])) if kind == "second" else None
    zeta = float(shape[1]) if kind == "second" else None
    reasons = []
    if not 0.001 <= gain <= 100:
        reasons.append("估计增益不是当前工具支持的 0.001～100 正增益对象。")
    if at_bound:
        reasons.append("形状参数触及搜索边界，当前记录不足以确定动态参数。")
    if information is not None and information < 1e-4:
        reasons.append("输出对动态参数变化不敏感，当前采样记录不能可靠分离这些参数。")
    if tau is not None and tau < dt*0.25:
        reasons.append("时间常数小于四分之一采样周期，动态变化没有被充分采到。")
    if tau is not None and tau > 2*duration:
        reasons.append("记录过短，未覆盖主要时间常数。")
    if kind == "second" and zeta <= 0.002:
        reasons.append("阻尼接近零，不能视为已确认的稳定振荡对象。")
    if not normalized <= 0.25 or val_r2 < 0.5 or train_r2 < 0.5:
        reasons.append("训练或留出回放误差过大，当前模板不能可靠解释这组记录。")
    return {"model_kind": kind, "label": MODELS[kind], "gain": gain, "tau": tau, "wn": wn, "zeta": zeta,
            "delay": float(delay*dt), "delay_samples": delay,
            "train_rmse": train_rmse, "train_r2": train_r2, "validation_rmse": val_rmse,
            "validation_r2": val_r2, "normalized_rmse": normalized,
            "score": normalized + 0.0015*_COMPLEXITY[kind],
            "complexity": _COMPLEXITY[kind], "quality_good": not reasons,
            "transferable": not reasons, "rejection_reason": " ".join(reasons), "rejection_reasons": reasons,
            "condition_number": condition, "parameter_at_bound": at_bound, "evaluations": evaluations,
            "shape_information": information,
            "shape": shape.tolist(), "coefficients": coeff.tolist(), "fit_y": fitted.tolist()}


def _recommend(result, budget):
    dt, gain, delay = result.stats["dt"], result.gain, result.delay
    if not 0.0001 <= dt <= 0.2:
        return {}, "采样周期超出当前控制仿真范围，请用合适采样周期重新采集。"
    kind, tau, wn = result.model_kind, result.tau, result.wn
    limit = min(10000.0, max(3.0, 2.0/gain))
    c = Config(model=kind, gain=gain, tau=tau or 0.25, wn=wn or 5.0,
               zeta=result.zeta if result.zeta is not None else 0.35,
               delay=delay, dt=dt, target=1.0, limit=limit, ki=0.0, kd=0.0,
               tf=max(dt*2, 0.01), noise=0.0, disturbance=0.0)
    if kind == "first":
        response_time = max(tau, 4*delay, 10*dt)
        c.kp, c.ki = tau/(gain*response_time), 1/(gain*response_time)
        duration = max(3.0, 9*response_time+delay)
        description = "一阶对象采用保守 PI 候选，并在相同模型、采样和限幅下检查跟踪。"
    elif kind == "position":
        response_time = max(tau/2, 4*delay, 10*dt)
        c.cascade, c.kp = True, 1/(5*response_time)
        c.inner_kp, c.inner_ki = tau/(gain*response_time), 1/(gain*response_time)
        c.rate_limit = max(0.1, 1/(2*response_time))
        duration = max(8.0, 45*response_time+delay)
        description = "积分惯性采用位置 / 速度串级 PI 候选；需要独立速度反馈。当前 CL1 仅有 u/y/r，不能据此直接部署串级控制。"
    elif kind == "double":
        frequency = min(2.0, 1/(4*delay+10*dt))
        c.kp, c.kd = frequency*frequency/gain, 1.8*frequency/gain
        duration = max(6.0, 12/frequency+delay)
        description = "双积分采用 PD 候选，微分取测量值并带滤波；需要可靠采样与速度变化信息。"
    else:
        frequency = wn*math.sqrt(1.5)
        c.kp = 0.5/gain
        c.kd = max(0.0, (1.8*frequency-2*result.zeta*wn)/(gain*wn*wn))
        c.ki = 0.3*wn/gain
        duration = max(6.0, 35/wn, 12*delay)
        description = "二阶对象采用带微分滤波的 PID 候选；推荐仅针对当前拟合模型和评价条件。"
    c.duration = min(120.0, 60000*dt, duration)
    candidates = []
    for scale in (1.0, 0.65, 0.4):
        budget.check()
        trial = Config(**asdict(c))
        trial.kp *= scale
        trial.ki *= scale
        if kind == "second":
            trial.kd *= math.sqrt(scale)
        try:
            trial.validate()
            trace = simulate(trial, cancel_event=budget.cancel_event)
            budget.check()
            measurement = metrics(trace, trial.limit)
            tail = float(np.sqrt(np.mean((1-np.asarray(trace.y[-max(3, len(trace.y)//10):]))**2)))
            if tail <= 0.12 and max(abs(value) for value in trace.y) <= 2.5:
                candidates.append((measurement["iae"]+0.05*measurement["peak_u"], trial,
                                   {"tail_rmse": tail, "peak_output": max(abs(value) for value in trace.y),
                                    "peak_input": measurement["peak_u"], "saturation_percent": measurement["saturation"],
                                    "sample_count": len(trace.t), "initial_output": 0.0, "initial_rate": 0.0,
                                    "target": 1.0, "hardware_validated": False}))
        except (ValueError, OverflowError):
            continue
    if not candidates:
        return {}, "当前有限候选或评价时长内未找到合格控制响应，保留模型供检查，暂不自动采用。"
    _, chosen, validation = min(candidates, key=lambda item: item[0])
    result.stats["controller_validation"] = validation
    result.stats["requires_speed_feedback"] = kind == "position"
    return asdict(chosen), description + " 控制候选从增量零初态评估；原记录初态保留在模型回放中。限幅和单位需按真实执行器核对，尚未写入设备。"


def _excitation_condition(inputs):
    # Four physical templates need more than one pure frequency or a ramp.
    # Lagged-input rank is a conservative experiment-design check; it does
    # not prove complete physical identifiability or independence from noise.
    columns = np.column_stack([inputs[lag:len(inputs)-4+lag] for lag in range(4)])
    centered = columns-np.mean(columns, axis=0)
    scales = np.max(np.abs(centered), axis=0)
    if np.any(scales <= 1e-12):
        raise ValueError("输入激励不足，请采集不同幅值、不同保持时间的多次输入变化。")
    design = np.column_stack((centered/scales, np.ones(len(columns))))
    singular = np.linalg.svd(design, compute_uv=False)
    condition = float(singular[0]/singular[-1]) if singular[-1] else math.inf
    if not math.isfinite(condition) or condition > 1e7:
        raise ValueError("输入激励模式过于单一，不能同时区分四种模板；请采集不同幅值和保持时间的多次变化，避免只有单一正弦或直线趋势。")
    return condition


def identify_candidates(t, u, y, max_delay=10, cancel_event=None):
    """Return one chosen IdentificationResult plus all four candidate summaries."""
    budget = _Budget(cancel_event)
    try:
        budget.check()
    except _BudgetExceeded:
        raise ValueError("自动比较的计算预算已用尽，请缩短记录或减小时延范围。") from None
    if isinstance(max_delay, bool) or not isinstance(max_delay, (int, np.integer)) or not 0 <= max_delay <= 30:
        raise ValueError("最大时延应为 0～30 个采样点的整数。")
    if any(np.iscomplexobj(values) for values in (t, u, y)):
        raise ValueError("自动比较只接受实数时间、输入和输出，请先确认数据列。")
    times, inputs, outputs = _data(t, u, y)
    if any(np.max(np.abs(values)) > 1e100 for values in (inputs, outputs)):
        raise ValueError("输入或输出的数量级过大，请先换算数据单位。")
    n = len(times)
    if not 60 <= n <= AUTO_MAX_SAMPLES:
        raise ValueError(f"自动比较需要 60～{AUTO_MAX_SAMPLES} 点，请截取有代表性的区间或明确重采样后再比较。")
    dt, uniform = _sampling(times)
    if not uniform:
        raise ValueError("自动模型比较需要等间隔采样；请先按固定周期重采样，不会静默改变数据。")
    train_end = int(n*0.7)
    threshold = max(float(np.ptp(inputs))*0.02, 1e-12)
    train_changes = int(np.count_nonzero(np.abs(np.diff(inputs[:train_end])) > threshold))
    val_changes = int(np.count_nonzero(np.abs(np.diff(inputs[train_end:])) > threshold))
    if train_changes < 2 or val_changes < 1:
        raise ValueError("自动比较需要更充分激励：前 70% 至少两次输入变化，后 30% 至少一次；单阶跃可改用阶跃法。")
    input_condition = _excitation_condition(inputs[:train_end])
    summaries, fitted_candidates = [], []
    exhausted = False
    for kind in ("first", "second", "position", "double"):
        fits, previous = [], None
        reason = "该模板没有可用的拟合结果。"
        for delay in range(int(max_delay)+1):
            try:
                budget.check()
                fitted = _fit_delay(kind, dt, inputs, outputs, train_end, delay, previous, budget)
                previous = fitted["shape"]
                fits.append(fitted)
            except _BudgetExceeded:
                exhausted, reason = True, "达到自动比较的计算预算，请缩小区间或最大时延。"
                break
            except (ValueError, np.linalg.LinAlgError, FloatingPointError) as exc:
                reason = str(exc)
        if fits:
            best = min(fits, key=lambda item: (item["score"], item["delay_samples"]))
            fitted_candidates.append(best)
            summaries.append({key: value for key, value in best.items() if key not in ("fit_y", "shape", "coefficients")})
        else:
            summaries.append({"model_kind": kind, "label": MODELS[kind], "gain": None, "tau": None, "wn": None,
                              "zeta": None, "delay": None, "score": None, "quality_good": False,
                              "train_rmse": None, "validation_rmse": None, "validation_r2": None,
                              "normalized_rmse": None, "condition_number": None,
                              "transferable": False, "rejection_reason": reason, "rejection_reasons": [reason]})
    if not fitted_candidates:
        raise ValueError("没有可用的自动辨识模型；" + ("计算预算已用尽，请缩短记录或减小时延范围。" if exhausted else "请检查激励、单位和初始状态。"))
    chosen = min(fitted_candidates, key=lambda item: (item["score"], item["complexity"]))
    alternatives = [item for item in fitted_candidates if item is not chosen]
    ambiguous = any(item["complexity"] <= chosen["complexity"] and
                    abs(item["normalized_rmse"]-chosen["normalized_rmse"]) <= max(0.005, chosen["normalized_rmse"]*0.15)
                    for item in alternatives)
    near = [item["model_kind"] for item in alternatives if abs(item["normalized_rmse"]-chosen["normalized_rmse"]) <= 0.01]
    reasons = list(chosen["rejection_reasons"])
    if ambiguous:
        reasons.append("几个不同模板的留出误差接近，当前记录不能可靠区分模型，暂不自动采用。")
    if exhausted:
        reasons.append("比较未在预算内完整完成，不能把部分结果当作四种模板的最终选型。")
    coeff, kind = chosen["coefficients"], chosen["model_kind"]
    equilibrium = float(coeff[1])
    initial_output = equilibrium + (float(coeff[2]) if kind in ("first", "second") else 0.0)
    initial_rate = float(coeff[-1]) if kind in ("second", "position", "double") else 0.0
    canonical = 0.001 <= chosen["gain"] <= 100
    stable = kind == "first" or (kind == "second" and chosen["zeta"] > 0.002)
    stats = {"method": "auto", "model_kind": kind, "dt": dt, "sample_count": n, "train_end": train_end,
             "warmup_samples": 0, "uniform_sampling": True, "validation_input_excited": val_changes >= 1,
             "train_rmse": chosen["train_rmse"], "train_r2": chosen["train_r2"],
             "validation_rmse": chosen["validation_rmse"], "validation_r2": chosen["validation_r2"],
             "validation_normalized_rmse": chosen["normalized_rmse"], "condition_number": chosen["condition_number"],
             "delay_samples": chosen["delay_samples"], "parameters_fit_on_validation": False,
             "selection_used_validation": True, "validation_used_for_selection": True,
             "initial_state_estimated": True, "parameter_at_bound": chosen["parameter_at_bound"],
             "shape_information": chosen["shape_information"],
             "positive_gain": chosen["gain"] > 0, "mapping_valid": canonical,
             "template_admissible": canonical, "stable": stable,
             "open_loop_stability": "asymptotically_stable" if stable else "integrating" if kind in ("position", "double") else "marginal",
             "ambiguous": ambiguous, "near_equivalent_models": near, "budget_exhausted": exhausted,
             "quality_good": not reasons, "rejection_reasons": reasons,
             "offset_semantics": "zero_input_equilibrium" if kind in ("first", "second") else "initial_output_origin_not_equilibrium",
             "linear_coefficients": coeff, "shape_parameters": chosen["shape"],
             "one_step_kind": "free_run_copy_not_one_step_validation", "one_step_rmse": None, "one_step_r2": None,
             "prehistory": "input held at first recorded value",
             "complexity_penalty": 0.0015*chosen["complexity"], "max_nfev_per_start": AUTO_MAX_NFEV,
             "max_delay_requested": int(max_delay), "train_input_changes": train_changes, "validation_input_changes": val_changes}
    stats["input_condition_number"] = input_condition
    a = math.exp(-dt/chosen["tau"]) if kind == "first" else None
    b = (1-a)*chosen["gain"] if a is not None else None
    intercept = (1-a)*equilibrium if a is not None else None
    result = IdentificationResult(kind, chosen["gain"] if canonical else None, chosen["tau"], chosen["delay"], equilibrium,
                                  a, b, intercept, chosen["fit_y"], list(chosen["fit_y"]), stats, "", not reasons,
                                  wn=chosen["wn"], zeta=chosen["zeta"], initial_output=initial_output, initial_rate=initial_rate,
                                  candidates=summaries)
    recommendation = ""
    if result.transferable:
        try:
            result.recommended_config, recommendation = _recommend(result, budget)
        except _BudgetExceeded:
            stats["budget_exhausted"] = True
            recommendation = "控制候选验证达到计算预算；模型保留为诊断结果，尚未完成自动推荐。"
        if not result.recommended_config:
            result.transferable = False
            stats["rejection_reasons"].append(recommendation)
    stats["quality_good"] = not stats["rejection_reasons"]
    lines = [f"在四种现有模板中选择：{MODELS[kind]}。前 70% 仅拟合参数与初态，后 30% 连续自由回放选择模型和整数时延。",
             "验证段参与选型，不能当作独立新实验；全过程不代入验证输出，也不在验证边界重置状态。",
             "评分为留出归一化 RMSE 加每个自由参数 0.0015 的复杂度代价；近似效果优先简单模型，不宣称真实阶次唯一。",
             "一阶、二阶的偏置是零输入平衡输出；积分模板的偏置仅表示初始输出原点，不能另行识别为平衡偏置。",
             "自动比较只评价自由回放；one_step 导出列为同一回放副本，不能据此宣称单步预测准确。"]
    if near:
        lines.append("相近候选：" + "、".join(MODELS[item] for item in near) + "；请用另一组变化输入复核。")
    if reasons:
        lines.extend(reasons)
    if recommendation:
        lines.append(recommendation)
    result.explanation = "\n".join(lines)
    stats["elapsed_seconds"] = time.monotonic()-budget.started
    return result


def replay_model(t, u, result, initial_y=None, initial_rate=None):
    """Replay continuous physical dynamics with exact delayed ZOH events.

    This accepts new, strictly increasing timestamps, including irregular ones.
    Initial states default to the training-fitted state, never measured later y.
    Input before the record is held at the first input, as in identification.
    """
    times, inputs = np.asarray(t, dtype=float), np.asarray(u, dtype=float)
    if times.ndim != 1 or inputs.ndim != 1 or len(times) != len(inputs) or len(times) < 2:
        raise ValueError("模型回放需要等长的一维时间与输入，至少两点。")
    if not np.all(np.isfinite(times)) or not np.all(np.isfinite(inputs)) or np.any(np.diff(times) <= 0):
        raise ValueError("模型回放需要有限数据和严格递增的时间。")
    if result.model_kind not in MODELS or result.gain is None or result.offset is None:
        raise ValueError("当前诊断结果不能映射为受支持的物理对象。")
    initial = result.initial_output if result.initial_output is not None else result.fit_y[0]
    value = float(initial if initial_y is None else initial_y)
    rate = float(result.initial_rate if initial_rate is None else initial_rate)
    if not math.isfinite(value) or not math.isfinite(rate):
        raise ValueError("初始输出和速度必须有限。")
    equilibrium = result.offset if result.model_kind in ("first", "second") else 0.0
    state, output = value-equilibrium, [value]
    events = times+result.delay
    for start, end in zip(times, times[1:]):
        source = max(0, int(np.searchsorted(events, start, side="right"))-1)
        event, left = max(1, source+1), float(start)
        while left < end:
            right = min(float(end), float(events[event]) if event < len(events) else float(end))
            if right > left:
                state, rate = advance(result.model_kind, state, rate, float(inputs[source]), right-left,
                                      result.gain, result.tau or 0.25, result.wn or 5.0, result.zeta if result.zeta is not None else 0.35)
                left = right
            if event < len(events) and events[event] <= left:
                source, event = event, event+1
            elif left >= end:
                break
        value = state+equilibrium
        if not math.isfinite(value) or not math.isfinite(rate):
            raise ValueError("模型回放超出有限数值范围。")
        output.append(float(value))
    return output
