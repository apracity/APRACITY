"""基于已辨识一阶对象的有限 PI/PID 参数搜索，不宣称全局或硬件最优。

PI 初始规则已核对 Skogestad (2003), equations (23)–(24):
Kp = tau / (K * (lambda + L)); Ti = min(tau, 4 * (lambda + L)).
这里 PI 的并联 Ki=Kp/Ti；额外 D 项仅是带滤波的搜索邻域，不冒称原文 PID 规则。
https://www.nt.ntnu.no/users/skoge/publications/2003/tuningPID/finalpaper.pdf
"""

from __future__ import annotations

import copy
import math
from dataclasses import dataclass, replace

from controllab.core.control_core import Config, SimulationCancelled, Trace, metrics, simulate


GOALS = {
    "balanced": "综合平衡",
    "low_overshoot": "优先减小超调",
    "fast": "优先快速跟踪",
    "smooth": "优先平缓输出",
}

WEIGHTS = {
    "balanced": {"normalized_iae": 1., "normalized_tail_rms": 2., "overshoot_ratio": 2.5,
                 "saturation_fraction": .12, "input_activity": .4, "input_effort": .03},
    "low_overshoot": {"normalized_iae": .8, "normalized_tail_rms": 2., "overshoot_ratio": 8.,
                      "saturation_fraction": .1, "input_activity": .3, "input_effort": .02},
    "fast": {"normalized_iae": 3., "normalized_tail_rms": 2., "overshoot_ratio": .8,
             "saturation_fraction": .04, "input_activity": .1, "input_effort": .01},
    "smooth": {"normalized_iae": .8, "normalized_tail_rms": 1.8, "overshoot_ratio": 2.,
               "saturation_fraction": .2, "input_activity": 2., "input_effort": .15},
}

SOURCE = "https://www.nt.ntnu.no/users/skoge/publications/2003/tuningPID/finalpaper.pdf"


@dataclass
class TuningResult:
    config: Config
    baseline: Trace | None
    recommended: Trace
    before_stats: dict
    after_stats: dict
    before_score: float | None
    after_score: float
    score: float
    goal: str
    explanation: str
    warnings: list[str]
    tested_count: int
    failed_count: int = 0


def _cancel(event):
    if event is not None and event.is_set():
        raise SimulationCancelled()


def _finite_number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必须是有限数值。")
    try:
        finite = math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise ValueError(f"{name} 必须是有限数值。")
    return float(value)


def _quality_gate(identification):
    stats = getattr(identification, "stats", None)
    if not isinstance(stats, dict) or stats.get("method") not in ("arx", "auto"):
        raise ValueError("自动整定需要 ARX 动态辨识或自动选型得到的一阶模型；请先完成拟合和验证。")
    if stats.get("method") == "auto" and (stats.get("model_kind") != "first" or stats.get("ambiguous", False)):
        raise ValueError("PI / PID 搜索需要无选型歧义的一阶对象；其他模型请采用辨识页对应的控制器建议。")
    checks = ((stats.get("uniform_sampling") is True, "自动整定需要等间隔采样的辨识记录。"),
              (stats.get("validation_input_excited") is True, "验证段输入变化不足，不能据此自动推荐；请补充包含变化输入的记录。"),
              (stats.get("parameters_fit_on_validation") is False, "需要拟合系数与验证段分开的 ARX 结果。"),
              (stats.get("stable") is True and stats.get("mapping_valid") is True and stats.get("positive_gain") is True,
               "当前辨识结果不能映射为正增益、稳定的一阶对象。"),
              (getattr(identification, "transferable", False) is True and stats.get("quality_good") is True,
               "模型验证未通过，先检查输入输出同步、异常值和对象阶次，再自动整定。"))
    for passed, reason in checks:
        if not passed:
            raise ValueError(reason)
    normalized_error = _finite_number(stats.get("validation_normalized_rmse"), "验证归一化误差")
    r2 = _finite_number(stats.get("validation_r2"), "验证 R²")
    if normalized_error < 0 or normalized_error > .35 or r2 < .5:
        raise ValueError("模型验证误差偏大：自动推荐需要归一化 RMSE≤0.35 且 R²≥0.5；这些只是本工具的筛选门槛。")
    condition = _finite_number(stats.get("condition_number"), "回归条件数")
    if condition > 1e6 or condition < 1:
        raise ValueError("回归条件数不适合自动整定；请采集激励更充分、相关性更低的输入记录。")
    gain = _finite_number(getattr(identification, "gain", None), "辨识增益 K")
    tau = _finite_number(getattr(identification, "tau", None), "辨识时间常数 τ")
    delay = _finite_number(getattr(identification, "delay", None), "辨识时延 L")
    if gain <= 0 or tau <= 0 or delay < 0:
        raise ValueError("自动推荐仅适用于 K>0、τ>0、L≥0 的稳定一阶惯性模型。")
    return gain, tau, delay


def score_trace(trace: Trace, config: Config, goal="balanced"):
    """用无量纲指标评价从零工作点开始的非零恒定阶跃；分数越小越好。"""
    if goal not in GOALS:
        raise ValueError("未知整定目标，请选择综合、低超调、快速或平缓。")
    amplitude = abs(config.target)
    if amplitude <= 1e-12:
        raise ValueError("自动整定需要非零阶跃幅值。")
    if len(trace.t) < 5 or len({len(trace.t), len(trace.r), len(trace.y), len(trace.u)}) != 1:
        raise ValueError("评价需要等长且至少 5 点的响应。")
    duration = trace.t[-1]-trace.t[0]
    if not math.isfinite(duration) or duration <= 0:
        raise ValueError("评价响应时长必须为正。")
    if not all(math.isfinite(v) for values in (trace.t, trace.r, trace.y, trace.u) for v in values):
        raise ValueError("响应包含非有限数值，不能评分。")
    if any(abs(r-config.target) > 1e-8*max(1, amplitude) for r in trace.r):
        raise ValueError("自动整定评分只适用于固定阶跃参考。")
    stats = metrics(trace, config.limit)
    tail_size = max(1, len(trace.y)//10)
    tail = trace.y[-tail_size:]
    direction = 1 if config.target > 0 else -1
    activity = abs(trace.u[0])+sum(abs(b-a) for a, b in zip(trace.u, trace.u[1:]))
    stats.update({
        "valid": True,
        "normalized_iae": stats["iae"]/(duration*amplitude),
        "normalized_tail_rms": math.sqrt(sum(((config.target-y)/amplitude)**2 for y in tail)/tail_size),
        "overshoot_ratio": max(0., max(direction*y/amplitude for y in trace.y)-1),
        "saturation_fraction": stats["saturation"]/100,
        "input_activity": activity/(2*config.limit),
        "input_effort": sum((u/config.limit)**2 for u in trace.u)/len(trace.u),
    })
    contributions = {key: weight*stats[key] for key, weight in WEIGHTS[goal].items()}
    score = sum(contributions.values())
    if not math.isfinite(score):
        raise ValueError("当前响应分数超出数值范围。")
    stats["score_contributions"] = contributions
    return float(score), stats


def _candidate_configs(base):
    # SIMC 的闭环时间常数种子，随后有限地改变积分与滤波 D 项。
    # 加上两采样周期下限以避免种子要求比数字更新速度更快的响应。
    configurations, seen = [], {(base.kp, base.ki, base.kd, base.tf, base.antiwindup)}
    filter_time = min(10., max(base.dt, .02*base.tau))
    for factor in (.05, .1, .2, .35, .5, .75, 1., 1.5, 2., 4.):
        desired_tau = max(2*base.dt, base.delay, factor*base.tau)
        kp = base.tau/(base.gain*(desired_tau+base.delay))
        integral_time = min(base.tau, 4*(desired_tau+base.delay))
        for integral_factor in (.5, 1., 2.):
            ki = kp/integral_time*integral_factor
            for derivative_factor in (0., .05, .15):
                kd = kp*base.tau*derivative_factor
                candidate = replace(base, kp=min(10000., kp), ki=min(10000., ki), kd=min(10000., kd),
                                    tf=filter_time if kd else base.tf, antiwindup=True)
                signature = (candidate.kp, candidate.ki, candidate.kd, candidate.tf, candidate.antiwindup)
                if signature not in seen:
                    seen.add(signature)
                    configurations.append(candidate.validate())
    # 保留真实 Ts，不静默降采样；长记录通过减少候选数量控制计算预算。
    samples = math.floor(base.duration/base.dt+1e-9)+1
    budget = min(90, max(12, 180000//samples))
    if len(configurations) > budget:
        indices = {round(i*(len(configurations)-1)/(budget-1)) for i in range(budget)}
        configurations = [configurations[i] for i in sorted(indices)]
    return configurations


def recommend_controller(identification, base_config: Config, goal="balanced", cancel_event=None, progress=None):
    """返回当前目标和限幅下受检候选中分数最低的 PI/PID；不写硬件或文件。"""
    if not isinstance(base_config, Config):
        raise ValueError("base_config 应为 Config 控制参数。")
    if not isinstance(goal, str) or goal not in GOALS:
        raise ValueError("未知整定目标，请选择综合、低超调、快速或平缓。")
    if progress is not None and not callable(progress):
        raise ValueError("progress 应为可调用的进度函数。")
    base = copy.deepcopy(base_config).validate()
    if base.controller != "pid":
        raise ValueError("自动整定当前搜索 PI/PID 参数；请先选择 PID 控制器。")
    gain, tau, delay = _quality_gate(identification)
    base = replace(base, model="first", gain=gain, tau=tau, delay=delay, signal="step", cascade=False).validate()
    if abs(base.target) <= 1e-12:
        raise ValueError("请设置一个非零的增量阶跃幅值，再推荐参数。")
    equilibrium = base.target/base.gain
    if abs(equilibrium) > base.limit*(1+1e-12):
        raise ValueError(f"目标超出当前输出限幅：该模型的最大稳态增量约为 ±{base.gain*base.limit:g}。请减小阶跃幅值或核对实际执行范围。")
    if base.disturb_at <= base.duration and abs(equilibrium-base.disturbance) > base.limit*(1+1e-12):
        raise ValueError("加入当前扰动后，执行量不足以维持目标；请调整实验条件再整定。")
    _cancel(cancel_event)
    candidates = _candidate_configs(base)
    total = len(candidates)+1
    tested = failed = 0
    baseline = best_trace = best_config = best_stats = before_stats = None
    before_score = best_score = None
    baseline_error = ""

    def notify():
        if progress is not None:
            progress({"tested": tested, "total": total, "best_score": best_score, "failed": failed})
        _cancel(cancel_event)

    for index, candidate in enumerate([base]+candidates):
        _cancel(cancel_event)
        try:
            trace = simulate(candidate, cancel_event=cancel_event)
            score, stats = score_trace(trace, candidate, goal)
        except SimulationCancelled:
            raise
        except (ValueError, OverflowError) as exc:
            failed += 1
            if index == 0:
                baseline_error = str(exc)
                before_stats = {"valid": False, "reason": baseline_error}
        else:
            if index == 0:
                baseline, before_score, before_stats = trace, score, stats
            if best_score is None or score < best_score-1e-12:
                best_score, best_trace, best_config, best_stats = score, trace, candidate, stats
        tested += 1
        notify()
    if best_config is None:
        raise ValueError("没有候选得到可评价的有限响应，请检查模型、限幅、采样周期和实验幅值。")
    warnings = ["验证段参与了 ARX 时延选择，仍需另一组新采集数据复核模型。",
                "这里只比较当前模型、阶跃幅值、采样周期、限幅和观测窗口；不代表全局最优或真实对象上的最佳参数。",
                "尚未做模型不确定性范围或硬件闭环验证，不会自动写入设备或部署 C 代码。"]
    if abs(equilibrium) >= .9*base.limit:
        warnings.append("目标已接近执行范围边界，剩余调节余量较小；更大的增益不能扩大稳态可达范围。")
    if base.duration < 5*base.tau+2*base.delay:
        warnings.append(f"本次观测窗口偏短；可尝试将时长延至约 {5*base.tau+2*base.delay:.4g} s，再比较尾段和振荡。")
    source_dt = identification.stats.get("dt")
    if isinstance(source_dt, (int, float)) and not math.isclose(base.dt, source_dt, rel_tol=1e-6):
        warnings.append("本次控制采样周期与辨识记录不同；已保留所选 Ts，移植前应核对实际执行周期。")
    offset = getattr(identification, "offset", None)
    if isinstance(offset, (int, float)) and offset:
        warnings.append(f"采用增量坐标；辨识得到的零输入输出偏置为 {offset:.6g}，不能把增量目标直接当成原始绝对量。")
    if baseline_error:
        warnings.append("原参数没有生成可评分响应："+baseline_error)
    improvement = (before_score-best_score)/before_score if before_score is not None and before_score > 1e-12 else 0.
    explanation = (f"目标：{GOALS[goal]}。比较 {tested} 组当前参数及有限 PI/PID 候选，"
                   f"选择当前模型内分数最低的一组；跳过 {failed} 组不可评价参数。\n"
                   "先根据模型增益、时间常数与时延生成 PI 初值，再搜索积分与滤波微分的邻域。\n"
                   "评分使用按阶跃幅值、观测时长和执行限幅归一化的误差、尾段、超调、饱和与输入变化量，分数越低越好。\n"
                   + (f"相对原参数，本模型内的该项综合分数降低约 {improvement*100:.2f}%。"
                      if improvement > 1e-9 else "本次搜索没有发现明显优于原参数的候选，保留最低分方案。"))
    return TuningResult(best_config, baseline, best_trace, before_stats, best_stats, before_score,
                        best_score, best_score, goal, explanation, warnings, tested, failed)
