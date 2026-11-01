"""Discrete P + lead/lag design and finite uncertainty experiments.

The design is separate from the active PID/LQR/MPC parameters. The plant is
the app's exact sampled ZOH model, including its fractional actuation delay.
"""
from __future__ import annotations

from dataclasses import asdict
from itertools import product
import math
import numpy as np
from scipy import signal
from scipy.optimize import linear_sum_assignment
from controllab.core.control_core import Config, metrics, simulate
from controllab.core.frequency_analysis import _plant_poly


def _finite(value, title, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{title} 应在 {low:g}～{high:g} 之间。")
    return float(value)


def design_compensator(config, gain=1., zero_hz=1., pole_hz=5., mode="lead", maximum_gain=20.):
    c = config.validate()
    if c.duration/c.dt >= 20000:
        raise ValueError("补偿设计最多计算 20000 点，请缩短时长或增大采样周期。")
    if c.delay/c.dt > 60:
        raise ValueError("执行时延超过 60 个采样周期，根轨迹阶数过高；请调整时延/采样周期，本页不近似删除时延。")
    gain = _finite(gain, "增益", 0., 1000.)
    maximum_gain = _finite(maximum_gain, "轨迹最大增益", .001, 1000.)
    if gain > maximum_gain:
        raise ValueError("当前增益不能大于轨迹最大增益。")
    if mode not in ("p", "lead", "lag"):
        raise ValueError("补偿类型请选择 P、超前或滞后。")
    if mode == "p":
        cn, cd = np.array([1.]), np.array([1.])
    else:
        z = _finite(zero_hz, "零点转折频率", 1e-5, .49/c.dt)
        p = _finite(pole_hz, "极点转折频率", 1e-5, .49/c.dt)
        if (mode == "lead" and p <= z) or (mode == "lag" and p >= z):
            raise ValueError("超前要求极点频率大于零点；滞后要求极点频率小于零点。")
        wz, wp = 2*np.pi*z, 2*np.pi*p
        cn, cd, _ = signal.cont2discrete(([wp/wz, wp], [1., wp]), c.dt, method="bilinear")
        cn = np.asarray(cn).ravel()
    pn, pd = _plant_poly(c)
    fn, fd = np.polymul(pn, cn), np.polymul(pd, cd)
    tf = getattr(c, "measurement_tf", 0.)
    alpha = tf/(tf+c.dt)
    hn, hd = (np.array([1-alpha, 0.]), np.array([1., -alpha])) if tf else (np.array([1.]), np.array([1.]))
    def closed(k):
        return np.polymul(k*fn, hd), np.polyadd(np.polymul(fd, hd), np.polymul(k*fn, hn))
    gains = np.unique(np.r_[np.linspace(0, maximum_gain, 101), gain])
    branches = []
    previous = None
    for k in gains:
        roots = np.roots(closed(k)[1]).astype(complex)
        if previous is not None and len(previous) == len(roots):
            _, order = linear_sum_assignment(abs(previous[:, None]-roots[None, :]))
            roots = roots[order]
        branches.append(roots)
        previous = roots
    numerator, denominator = closed(gain)
    poles = np.roots(denominator)
    stable = bool(np.all(abs(poles) < 1-1e-9))
    count = min(20000, int(round(c.duration/c.dt))+1)
    times = np.arange(count)*c.dt
    if gain:
        _, output = signal.dlsim((numerator, denominator, c.dt), np.ones(count))
        output = output.ravel()
    else:
        output = np.zeros(count)
    if not np.all(np.isfinite(output)) or np.max(abs(output)) > 1e100:
        raise ValueError("所选补偿使有限时长响应超出数值范围，请降低增益或缩短时长。")
    f = np.geomspace(max(.001, 1/(c.duration*20)), .499/c.dt, 700)
    zz = np.exp(2j*np.pi*f*c.dt)
    controller = gain*np.polyval(cn, zz)/np.polyval(cd, zz)
    plant = np.polyval(pn, zz)/np.polyval(pd, zz)
    loop = controller*plant*np.polyval(hn, zz)/np.polyval(hd, zz)
    return dict(t=times, output=output, poles=poles, stable=stable, gains=gains, branches=np.array(branches),
                frequency=f, magnitude_db=20*np.log10(np.maximum(abs(loop), 1e-30)),
                phase_deg=np.unwrap(np.angle(loop))*180/np.pi, b=(gain*cn).tolist(), a=cd.tolist(),
                config=asdict(c), mode=mode, gain=gain,
                settings=dict(gain=gain, zero_hz=zero_hz, pole_hz=pole_hz, maximum_gain=maximum_gain),
                note="独立 P+补偿实验，单位阶跃、线性且不限幅；不替换当前控制器。量化非线性未计入极点。零极点由双线性变换离散化；执行时延使用ZOH采样模型。")


def uncertainty_scan(config, percent=20., delay_extra=.02, cancel_event=None):
    c = config.validate()
    spread = _finite(percent, "不确定性百分比", 0., 80.)/100
    extra = _finite(delay_extra, "附加时延", 0., 1.)
    time_key = "wn" if c.model == "second" else None if c.model == "double" else "tau"
    scenarios = [dict(label="名义", config=c)]
    seen = {tuple(sorted(asdict(c).items()))}
    choices = product((-1, 1), (0,) if time_key is None else (-1, 1), (-1, 1))
    for kg, kt, kd in choices:
        values = asdict(c)
        values["gain"] *= 1+kg*spread
        if time_key:
            values[time_key] *= 1+kt*spread
        values["delay"] = max(0., c.delay+kd*extra)
        label = f"K{kg*spread:+.0%}/"+(f"{time_key}{kt*spread:+.0%}/" if time_key else "")+f"L{kd*extra:+.3g}s"
        try:
            other = Config.from_dict(values)
        except ValueError as exc:
            scenarios.append(dict(label=label, config=None, error="参数超出已支持范围："+str(exc)))
            continue
        key = tuple(sorted(asdict(other).items()))
        if key in seen:
            continue
        seen.add(key)
        scenarios.append(dict(label=label, config=other))
    results = []
    for item in scenarios:
        if cancel_event is not None and cancel_event.is_set():
            from controllab.core.control_core import SimulationCancelled
            raise SimulationCancelled()
        if item.get("error"):
            results.append(dict(**item, trace=None, stats={"finite_record_bounded": False}))
            continue
        try:
            trace = simulate(item["config"], cancel_event=cancel_event)
            stats = metrics(trace, item["config"].limit)
            stats["finite_record_bounded"] = bool(all(math.isfinite(v) and abs(v) < 1e10 for v in trace.y))
            results.append(dict(**item, trace=trace, stats=stats))
        except (ValueError, OverflowError) as exc:
            results.append(dict(**item, trace=None, stats={"finite_record_bounded": False}, error=str(exc)))
    return dict(scenarios=results, percent=percent, delay_extra=delay_extra,
                note="有限角点试验，不是整个不确定参数集合的稳定证明；有限时长有界也不能证明渐近稳定。")


def recommend_under_variation(config, percent=20., delay_extra=.02, cancel_event=None):
    """Compare five local PID choices using their worst finite-corner score."""
    from controllab.core.auto_tuning import score_trace
    c = config.validate()
    if c.controller != "pid" or c.signal != "step" or abs(c.target) < 1e-12:
        raise ValueError("模型变化下的局部推荐需要 PID / 串级及非零阶跃目标。")
    if c.duration/c.dt > 20000:
        raise ValueError("局部推荐每条最多 20000 点，请先缩短实验时长。")
    candidates, seen = [], set()
    for key, factor in ((None, 1.), ("kp", .8), ("kp", 1.2), ("ki", .8), ("ki", 1.2)):
        values = asdict(c)
        if key:
            values[key] *= factor
        label = "当前" if key is None else f"{key}×{factor:g}"
        try:
            candidate = Config.from_dict(values)
        except ValueError as exc:
            candidates.append(dict(config=None, worst_score=None, error=str(exc), scan=None, label=label))
            continue
        identity = (candidate.kp, candidate.ki, candidate.kd)
        if identity in seen:
            continue
        seen.add(identity)
        scan = uncertainty_scan(candidate, percent, delay_extra, cancel_event)
        scores = []
        error = None
        for item in scan["scenarios"]:
            if item.get("error") or item["trace"] is None:
                error = item.get("error", "角点未完成")
                break
            try:
                score, _ = score_trace(item["trace"], item["config"], "balanced")
            except ValueError as exc:
                error = str(exc)
                break
            scores.append(score)
        candidates.append(dict(config=candidate, worst_score=None if error else max(scores),
                               error=error, scan=scan, label=label))
    valid = [item for item in candidates if item["worst_score"] is not None]
    if not valid:
        raise ValueError("所有局部候选均有无效工况，未给出可采用建议。")
    best = min(valid, key=lambda item: item["worst_score"])
    return dict(best=best, candidates=candidates, source=asdict(c),
                note="只比较当前参数附近的有限候选及所设角点，不是全局最优或鲁棒稳定保证；采用后需重新采集复验。")
