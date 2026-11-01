"""实测闭环复核与有限局部微调；只产生预测，不连接或修改设备。

约定 u[k] 在 t[k] 更新并零阶保持；y[k] 是本次更新前的采样值。
offset 是零输入输出偏置：绝对输出 = 模型状态 + offset，u 不减偏置。
与 control_core 相同，未知的记录前控制量按零处理，控制器状态从零复位。
外环 PID 的 b/c/积分分离及内环 1-DOF 设置与主仿真一致。
启用速度观测器时，只用首个输出初始化观测器输出，未知速度先验为零；
本拍先用上一拍估计算控制，再把预测 u/y 送入观测器，不使用隐藏模型速度。
ARX 普通最小二乘在有噪声的闭环数据上可能有偏；通过门槛也不是硬件验证。
"""

from __future__ import annotations

import copy
import json
import math
from bisect import bisect_right
from dataclasses import dataclass, replace
from numbers import Real
from statistics import median

from controllab.core.auto_tuning import GOALS, WEIGHTS, recommend_controller
from controllab.core.control_core import Config, MeasurementChain, PID, SimulationCancelled, Trace, advance, metrics
from controllab.core.model_identification import identify_model


@dataclass
class ReviewResult:
    t: list
    r: list
    real_y: list
    model_y: list
    real_u: list
    model_u: list
    config: Config
    offset: float
    initial_rate: float
    source: dict
    stats: dict
    explanation: str
    warnings: list[str]


@dataclass
class RefinementResult:
    status: str
    reason: str
    config: Config
    before_replay: ReviewResult
    after_replay: ReviewResult | None
    identification: object | None
    changed_percent: dict
    score_before: float | None
    score_after: float | None
    tested_count: int
    goal: str
    explanation: str
    warnings: list[str]


def _cancel(event):
    if event is not None and event.is_set():
        raise SimulationCancelled()


def _number(value, name, bound=1e8):
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{name} 必须是有限数值。")
    try:
        value = float(value)
    except (ValueError, OverflowError):
        raise ValueError(f"{name} 超出数值范围。") from None
    if not math.isfinite(value) or abs(value) > bound:
        raise ValueError(f"{name} 必须为绝对值不超过 {bound:g} 的有限数值。")
    return value


def _series(values, name, bound=1e8):
    if isinstance(values, (str, bytes, dict)):
        raise ValueError(f"{name} 必须是一维数值序列。")
    try:
        result = [_number(value, name, bound) for value in values]
    except TypeError:
        raise ValueError(f"{name} 必须是一维数值序列。") from None
    if not 5 <= len(result) <= 150000:
        raise ValueError("响应复核需要 5～150000 个采样点。")
    return result


def _source(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError("记录出处 source 应为普通 JSON 对象。")
    try:
        # JSON round-trip rejects arbitrary runtime objects and makes a private copy.
        encoded = json.dumps(value, ensure_ascii=False, allow_nan=False)
        if len(encoded) > 10000:
            raise ValueError("记录出处信息过长。")
        result = json.loads(encoded)
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError("记录出处 source 需要有限、可保存的 JSON 信息。") from exc
    for key in ("device_config_confirmed", "filtered"):
        if key in result and type(result[key]) is not bool:
            raise ValueError(f"source.{key} 应为布尔值。")
    return result


def _validated(t, r, y, u, config, offset, initial_rate, source):
    if not isinstance(config, Config):
        raise ValueError("config 应为 Config 控制参数。")
    c = copy.deepcopy(config).validate()
    ts = _series(t, "时间 t", 1e15)
    refs, ys, us = (_series(values, name) for values, name in ((r, "参考 r"), (y, "输出 y"), (u, "输入 u")))
    if len({len(ts), len(refs), len(ys), len(us)}) != 1:
        raise ValueError("时间、参考 r、实测 y 和实际输入 u 应等长；不能补造控制量。")
    gaps = [b-a for a, b in zip(ts, ts[1:])]
    if any(not math.isfinite(g) or g <= 0 for g in gaps):
        raise ValueError("时间必须严格递增，不能重复或倒序。")
    dt = median(gaps)
    if max(abs(g-dt) for g in gaps) > max(1e-9, .001*dt):
        raise ValueError("复核需要等间隔记录（时间间隔偏差不得超过 0.1%）；请先处理时间轴。")
    if abs(dt-c.dt) > max(1e-9, .001*c.dt):
        raise ValueError(f"记录 Ts={dt:g} s 与部署参数 Ts={c.dt:g} s 不一致；不会静默重采样或改动控制周期。")
    if c.controller == "mpc" and len(ts) > 3001:
        raise ValueError("MPC 响应复核最多 3001 点，请截取连续实验区间。")
    off = _number(offset, "输出偏置 offset")
    rate_source = "provided"
    if initial_rate is None:
        rate_source = "not_used" if c.model == "first" else "estimated_first_points"
        # Initial state only: a short forward secant is deliberately disclosed.
        end = min(3, len(ts)-1)
        rate = 0. if c.model == "first" else (ys[end]-ys[0])/(ts[end]-ts[0])
    else:
        rate = _number(initial_rate, "初始速度 initial_rate")
    rate = _number(rate, "初始速度 initial_rate")
    return ts, refs, ys, us, c, off, rate, rate_source, _source(source)


def _replay(t, refs, initial_y, initial_rate, c, offset, cancel_event):
    """Independent predicted feedback with the simulator's controller semantics.

    The plant initial rate may be supplied/estimated, but the observer receives
    no hidden rate: it starts at (initial_y-offset, 0), uses v_hat=0 on the first
    control sample, and then consumes only this replay's own u/y, after control.
    """
    _cancel(cancel_event)
    pid = PID(c.kp, c.ki, c.kd, c.dt, c.tf, c.rate_limit if c.cascade else c.limit, c.antiwindup,
              c.b, c.c, c.integral_separation)
    # Outer-loop setpoint weights/separation do not leak into the velocity PI.
    inner = PID(c.inner_kp, c.inner_ki, 0., c.dt, c.tf, c.limit, c.antiwindup, 1., 0., 0.)
    controller = None
    if c.controller != "pid":
        from controllab.core.advanced_control import make_controller
        controller = make_controller(c)
    times = [value-t[0] for value in t]
    events = [value+c.delay for value in times]
    y, rate = initial_y-offset, initial_rate
    observer = None
    if controller is not None and c.observer != "off":
        from controllab.core.observer import StateObserver
        try:
            observer = StateObserver(c, kind=c.observer, pole_factor=c.observer_pole_factor,
                                     process_var=c.observer_q, measurement_var=c.observer_r)
        except ValueError as exc:
            raise ValueError(f"速度观测器配置失败：{exc}") from exc
        observer.reset(y0=y, v0=0.)
    v_hat = 0.
    out, controls, rates, measured_values, raw_values = [], [], [], [], []
    measurement = MeasurementChain(c)
    for k, time in enumerate(times):
        _cancel(cancel_event)
        measured = measurement.update(y)
        command = (controller.step(refs[k]-offset, measured, v_hat if observer is not None else rate) if controller is not None
                   else pid.step(refs[k]-offset, measured))
        if c.cascade and controller is None:
            command = inner.step(command, rate)
        if observer is not None:
            try:
                _, v_hat = observer.update(command, measured)
            except ValueError as exc:
                raise ValueError(f"速度观测器在 {time:g} s 更新失败：{exc}") from exc
        out.append(y+offset)
        controls.append(command)
        rates.append(rate)
        measured_values.append(measured+offset)
        raw_values.append(y+offset)
        if k+1 == len(times):
            break
        end, start = times[k+1], time
        # A delayed command changes at t[j]+L, including fractional-sample L.
        source_idx = bisect_right(events, start+1e-12)-1
        while start < end-1e-12:
            switch = events[source_idx+1] if source_idx+1 <= k else end
            boundary = min(end, max(start, switch))
            span = boundary-start
            if span > 1e-12:
                applied = controls[source_idx] if source_idx >= 0 else 0.
                y, rate = advance(c.model, y, rate, applied, span, c.gain, c.tau, c.wn, c.zeta)
            if not math.isfinite(y) or not math.isfinite(rate) or max(abs(y), abs(rate)) > 1e8:
                raise ValueError("模型闭环响应超出计算范围，请检查参数或截取实验区间。")
            start = boundary
            source_idx += 1
    return Trace(t[:], refs[:], out, controls, measured_values, rates, "同参考模型预测", raw_measured=raw_values)


def _kind(r):
    scale = max(1., max(map(abs, r)))
    changes = sum(abs(b-a) > 1e-7*scale for a, b in zip(r, r[1:]))
    return "constant" if changes == 0 else "step" if changes == 1 else "trajectory"


def compare_recording(t, r, y, u, config, offset=0., initial_rate=None, cancel_event=None, source=None):
    """Compare reset-state model replay against an actual r/u/y record, without I/O.

    Validation precedes cancellation. Small accepted timestamp jitter is preserved
    for plant integration; controller integration still uses the stated Config.dt.
    Synthetic Config.noise/disturbance are omitted from this real-recording replay.
    """
    t, r, y, u, c, offset, rate, rate_source, source = _validated(
        t, r, y, u, config, offset, initial_rate, source)
    predicted = _replay(t, r, y[0], rate, c, offset, cancel_event)
    observer_enabled = c.controller != "pid" and c.observer != "off"
    actual = Trace(t[:], r[:], y[:], u[:], y[:], [0.]*len(t), "原实测")
    output_error = [a-b for a, b in zip(y, predicted.y)]
    input_error = [a-b for a, b in zip(u, predicted.u)]
    rms = lambda values: math.sqrt(sum(v*v for v in values)/len(values))
    real_stats, model_stats = metrics(actual, c.limit), metrics(predicted, c.limit)
    reference_kind = _kind(r)
    if reference_kind == "trajectory":
        # Explicit even if core metric definitions are extended in future.
        for stats in (real_stats, model_stats):
            for key in ("overshoot", "rise", "settling", "tail_error"):
                stats[key] = None
    stats = {"output_rmse": rms(output_error), "output_mae": sum(map(abs, output_error))/len(t),
             "control_rmse": rms(input_error), "control_mae": sum(map(abs, input_error))/len(t),
             "tracking_rmse_real": real_stats["rmse"], "tracking_rmse_model": model_stats["rmse"],
             "real": real_stats, "model": model_stats, "reference_kind": reference_kind,
             "dt": median(b-a for a, b in zip(t, t[1:])), "sample_count": len(t), "duration": t[-1]-t[0],
             "initial_rate_source": rate_source, "device_config_confirmed": source.get("device_config_confirmed", False),
             "observer_requested": c.observer, "observer_enabled": observer_enabled,
             "observer_mode": c.observer if observer_enabled else "off",
             "observer_initial_output": y[0]-offset if observer_enabled else None,
             "observer_initial_rate": 0. if observer_enabled else None,
             "observer_feedback_timing": "previous_estimate_after_control_update" if observer_enabled else None,
             "observer_delay_compensation": False if observer_enabled else None,
             "input_exceeds_limit": max(map(abs, u)) > c.limit*(1+1e-6)}
    warnings = ["用首个实测输出与所给初始变化率初始化对象，随后独立闭环预测；没有逐点代入实测输出。",
                "记录前的输入历史未知，按零输入处理；PID 积分、微分和 MPC 计划从复位状态开始，初段误差可能来自状态不一致。",
                "执行量 u 的偏差也可能来自单位、时序、初始积分或额外控制环节；不能据此证明模型或部署参数正确。",
                "模型回放使用原始时间轴及所给固定控制周期，不增加测量噪声或仿真页的人为扰动。"]
    if not source.get("device_config_confirmed", False):
        warnings.append("未确认实际设备使用了这份参数；此处配置仅为用户提供的比较条件。")
    if rate_source == "estimated_first_points":
        warnings.append("初始速度由前 4 个输出点的斜率估计，会使用少量后续观测且对噪声敏感；它不是实测速度状态。")
    if observer_enabled:
        warnings.append("观测器输出只用首个实测 y-offset 初始化，速度先验及首拍速度反馈均为 0；即使提供对象初始速度，也不把隐藏模型速度送入观测器或控制器。")
        warnings.append("LQR/MPC 先使用上一拍估计计算控制，再将本回放自己预测的 u/y 送入观测器，保留一拍估计延迟；后续实测 y/u 不进入预测反馈。")
        warnings.append("观测器按所给 Q/R 或极点倍数重建，未知设备估计状态和历史不复现；名义观测器不补偿额外执行时延，尚不能据此验证真实传感器估计误差。")
        if c.model == "first":
            warnings.append("一阶模型没有速度状态；观测器不会构造不存在的速度，速度反馈保持 0。")
    elif c.controller != "pid" and c.model != "first":
        warnings.append("LQR/MPC 观测器关闭，后续使用理想模型速度反馈，实际设备的状态估计误差没有在此复现。")
    elif c.controller == "pid" and c.observer != "off":
        warnings.append("速度观测器仅用于 LQR/MPC；当前 PID/串级与主仿真一样忽略 observer 设置。")
    if reference_kind == "constant":
        warnings.append("记录内参考恒定，阶跃类指标仅描述从录制初值到目标的过渡；不证明录制开始时真实发生了阶跃。")
    if reference_kind == "step":
        warnings.append("单次参考变化的经典指标假定阶跃前状态适合比较；有限观测窗的调节时间不代表长期稳定证明。")
    if stats["input_exceeds_limit"]:
        warnings.append("记录中的实际 u 超出所给限幅，请核对单位、列映射和部署条件。")
    explanation = ("对同一条实测参考 r 回放控制器和模型，比较实际 y/u 与预测 y/u。"
                   "r、y 使用绝对输出坐标，进入模型前同时减 offset，预测输出再加回；u 保持原执行量坐标。"
                   "输出 RMSE 展示本记录内模型与实测的差异；候选回放只能作为模型预测，不能当作改参后的新实测。")
    _cancel(cancel_event)
    return ReviewResult(t, r, y, predicted.y, u, predicted.u, c, offset, rate, source, stats, explanation, warnings)


def _trajectory_score(review, goal):
    """Dimensionless objective for the same finite arbitrary reference trajectory."""
    c, t, r, y, u = review.config, review.t, review.r, review.model_y, review.model_u
    amplitude = max(max(r)-min(r), max(abs(v-review.offset) for v in r),
                    abs(r[0]-y[0]), 1e-9)
    error = [(a-b)/amplitude for a, b in zip(r, y)]
    duration = t[-1]-t[0]
    iae = sum((abs(a)+abs(b))*.5*(tb-ta) for a, b, ta, tb in zip(error, error[1:], t, t[1:]))/duration
    tail = error[-max(1, len(t)//10):]
    # Classical overshoot applies only to a single transition; for a general
    # trajectory low_overshoot instead penalizes excursions outside its envelope.
    if review.stats["reference_kind"] != "trajectory":
        overshoot = (review.stats["model"]["overshoot"] or 0.)/100
    else:
        lo, hi = min(min(r), y[0]), max(max(r), y[0])
        overshoot = max(0., max(y)-hi, lo-min(y))/amplitude
    values = {"normalized_iae": iae, "normalized_tail_rms": math.sqrt(sum(v*v for v in tail)/len(tail)),
              "overshoot_ratio": overshoot, "saturation_fraction": review.stats["model"]["saturation"]/100,
              "input_activity": (abs(u[0])+sum(abs(b-a) for a, b in zip(u, u[1:])))/(2*c.limit),
              "input_effort": sum((v/c.limit)**2 for v in u)/len(u)}
    score = sum(WEIGHTS[goal][key]*value for key, value in values.items())
    if not math.isfinite(score):
        raise ValueError("轨迹评价超出数值范围。")
    review.stats["refinement_score"] = score
    review.stats["refinement_score_terms"] = values
    return score


def _refine_auto(record, original, initial_review, goal, cancel_event, progress):
    """Same-template physical refit followed by sparse coordinate neighbors.

    Integrating templates deliberately do not require asymptotic open-loop
    stability. Their fitted output origin is not a physical equilibrium bias.
    """
    before, identification = initial_review, None
    fields = (["kp", "ki", "kd"]+(["inner_kp", "inner_ki"] if original.cascade else [])
              if original.controller == "pid" else ["qy", "qv", "effort"]
              if original.controller == "lqr" else ["qy", "effort", "smoothness"])
    warnings = initial_review.warnings[:] + [
        "基于实际闭环 u/y 比较四种物理模板；反馈与测量噪声相关可能使普通最小二乘产生偏差。",
        "后 30% 数据参与模型和时延选择，仍需另一组新实验；质量门槛不构成硬件验证。",
        "实际 y 只属于原实验，候选参数仅在同一参考和更新模型上产生反事实预测，不会下发设备。"]

    def blocked(reason):
        return RefinementResult("blocked", reason, copy.deepcopy(original), before, None, identification,
                                {key: 0. for key in fields}, None, None, 0, goal,
                                "保留实测比较，未生成可应用的微调推荐："+reason, warnings)

    def notify(stage, tested=0, total=0, best_score=None, failed=0):
        if progress is not None:
            progress({"stage": stage, "tested": tested, "total": total, "best_score": best_score, "failed": failed})
        _cancel(cancel_event)

    if len(before.t) > 5000:
        return blocked("四模板重辨识最多 5000 点，请截取有代表性的连续区间；不会静默降采样。")
    if original.controller == "mpc" and len(before.t) > 1000:
        return blocked("MPC 微调最多 1000 点，请截取连续区间；预测步数保持不变，最多比较 9 组局部参数。")
    if original.delay/original.dt > 10:
        return blocked("多模型微调仅搜索至多 10 个采样周期的时延，请先核对周期或单独辨识。")
    notify("identification")
    try:
        identification = identify_model(before.t, before.real_u, before.real_y, method="auto",
            max_delay=min(10, max(2, math.ceil(original.delay/original.dt)+2)), cancel_event=cancel_event)
    except SimulationCancelled:
        raise
    except (ValueError, OverflowError) as exc:
        return blocked(str(exc))
    _cancel(cancel_event)
    stats = identification.stats
    if identification.model_kind != original.model:
        return blocked("本轮辨识选型与登记模型不同，请先核查模型、量纲和记录；微调不会静默更换对象类型。")
    if stats.get("ambiguous") is not False or stats.get("budget_exhausted") is not False:
        return blocked("模型选型存在歧义或未完成全部比较，不能据此推荐局部参数。")
    if (not identification.transferable or stats.get("quality_good") is not True or
            stats.get("uniform_sampling") is not True or stats.get("validation_input_excited") is not True or
            stats.get("parameters_fit_on_validation") is not False):
        return blocked("重辨识模型未通过采样、激励和留出回放质量门槛，请先检查记录与模型。")
    try:
        error = _number(stats.get("validation_normalized_rmse"), "留出归一化误差")
        r2 = _number(stats.get("validation_r2"), "留出 R²")
        condition = _number(stats.get("condition_number"), "回归条件数")
        if error < 0 or error > .25 or r2 < .5 or condition < 1 or condition > 1e6:
            return blocked("留出误差、R² 或回归条件数不适合微调，请补充激励更充分的新记录。")
        gain = _number(identification.gain, "新模型增益")
        delay = _number(identification.delay, "新模型时延")
        replacements = {"gain": gain, "delay": delay}
        if original.model in ("first", "position"):
            replacements["tau"] = _number(identification.tau, "新模型时间常数")
        if original.model == "second":
            replacements.update(wn=_number(identification.wn, "新模型固有频率"),
                                zeta=_number(identification.zeta, "新模型阻尼比"))
        updated = replace(original, **replacements).validate()
        if original.model in ("first", "second"):
            model_offset = _number(identification.offset, "新模型平衡输出偏置")
            if max(abs(r-model_offset) for r in before.r) > updated.gain*updated.limit*(1+1e-9):
                return blocked("参考目标超出重辨识模型和当前执行限幅的稳态可达范围。")
        else:
            model_offset = before.offset
            warnings.append("积分对象的拟合 offset 仅为初始输出原点；保留登记的输出原点，不把拟合初态当作新的平衡偏置。")
        if original.model in ("first", "position") and before.stats["duration"] < 4*updated.tau+2*updated.delay:
            return blocked("记录窗口短于约 4τ+2L，请补充完整过渡及尾段数据。")
        new_before = compare_recording(before.t, before.r, before.real_y, before.real_u, updated, model_offset,
                                      record.get("initial_rate"), cancel_event, before.source)
        baseline_score = _trajectory_score(new_before, goal)
    except SimulationCancelled:
        raise
    except (ValueError, OverflowError, TypeError) as exc:
        return blocked("更新模型的原参数闭环不能可靠评价："+str(exc))
    before = new_before
    bounds = {"qy": (.001, 10000.), "qv": (0., 10000.), "effort": (.0001, 10000.),
              "smoothness": (0., 10000.)}
    candidates = [updated]
    for key in fields:
        value = getattr(original, key)
        if value == 0:
            continue
        for factor in (.75, 1.25):
            lo, hi = bounds.get(key, (0., 10000.))
            changed = max(lo, min(hi, value*factor))
            if changed != value:
                candidates.append(replace(updated, **{key: changed}).validate())
    # Exactly two single-coordinate neighbors per nonzero parameter, no grid.
    assert len(candidates) <= (9 if original.controller == "mpc" else 11)
    best, best_score, failed = before, baseline_score, 0
    notify("search", 1, len(candidates), best_score, failed)
    for tested, candidate in enumerate(candidates[1:], 2):
        _cancel(cancel_event)
        try:
            review = compare_recording(before.t, before.r, before.real_y, before.real_u, candidate, model_offset,
                                       record.get("initial_rate"), cancel_event, before.source)
            score = _trajectory_score(review, goal)
            if score < best_score-1e-12:
                best, best_score = review, score
        except SimulationCancelled:
            raise
        except (ValueError, OverflowError):
            failed += 1
        notify("search", tested, len(candidates), best_score, failed)
    changed = {key: 100*(getattr(best.config, key)/getattr(original, key)-1) if getattr(original, key) else 0.
               for key in fields}
    status = "recommended" if best_score < baseline_score-1e-12 else "unchanged"
    reason = ("更新模型上的有限坐标邻域找到更低分候选。" if status == "recommended" else
              "有限坐标邻域未发现更低分候选，保留原控制参数。")
    warnings += ["各非零控制参数仅比较原值 ±25% 的逐坐标邻居，零参数保持零；预测步数 N、周期、限幅和滤波设置保持不变。",
                 "低分只针对当前参考和有限观测窗；不保证全局最优、抗模型误差能力或真实装置改参后改善。"]
    explanation = (reason+f" 比较 {len(candidates)} 组局部参数，跳过 {failed} 组不可评价参数。"
                   "重辨识必须与登记对象同类型且没有选型歧义，原参数和候选均使用同一更新模型与同一参考。"
                   "按跟踪、尾段、超调/轨迹包络外偏离、饱和和执行量变化评分；不对原实测曲线假设改参后的结果。")
    _cancel(cancel_event)
    return RefinementResult(status, reason, copy.deepcopy(best.config), before, best, identification, changed,
                            baseline_score, best_score, len(candidates), goal, explanation, warnings)


def refine_from_recording(record, deployed_config, goal="balanced", offset=0., cancel_event=None, progress=None):
    """Refit actual u/y, then compare bounded PID neighbors on predicted same-r loops.

    Returns blocked for inadequate/unsupported data, preserving the original
    comparison. Malformed data raise ValueError; cancellation raises
    SimulationCancelled. No parameter is applied to any device.
    """
    if not isinstance(record, dict) or not all(key in record for key in ("t", "r", "y", "u")):
        raise ValueError("record 需要实际采集的 t、r、y、u 四个序列。")
    if not isinstance(goal, str) or goal not in GOALS:
        raise ValueError("未知微调目标，请选择综合、低超调、快速或平缓。")
    if progress is not None and not callable(progress):
        raise ValueError("progress 应为可调用的进度函数。")
    before = compare_recording(record["t"], record["r"], record["y"], record["u"], deployed_config,
                               offset, record.get("initial_rate"), cancel_event, record.get("source"))
    original = copy.deepcopy(before.config)
    identification = None
    warnings = before.warnings[:] + [
        "从实际闭环 u/y 重辨识；测量噪声与反馈相关可能使普通 ARX 最小二乘产生偏差，质量门槛不能消除该偏差。",
        "ARX 后 30% 数据参与时延选择，仍需另一组新实验复核；没有执行硬件验证或自动下发。",
        "实际 y 只属于原实验；候选参数只对更新模型和同一参考轨迹作反事实预测。"]

    def blocked(reason):
        return RefinementResult("blocked", reason, original, before, None, identification,
                                {key: 0. for key in ("kp", "ki", "kd")}, None, None, 0, goal,
                                "保留实测比较，未生成可应用的微调推荐："+reason, warnings)

    def notify(stage, tested=0, total=0, best_score=None, failed=0):
        if progress is not None:
            progress({"stage": stage, "tested": tested, "total": total, "best_score": best_score, "failed": failed})
        _cancel(cancel_event)

    if before.source.get("filtered", False):
        return blocked("请使用同步原始 u/y 记录微调；滤波后的记录可能改变相位与时延。")
    if len(before.t) < 100:
        return blocked("微调至少需要 100 点，并让训练与验证区间都包含变化输入。")
    if len(before.t) > 12000:
        return blocked("请截取至多 12000 点的连续有效区间再微调；不会静默降采样。")
    if before.stats["input_exceeds_limit"]:
        return blocked("实测 u 超出部署参数限幅，请先核对量纲、列映射和限幅。")
    if original.controller != "pid" or original.cascade or original.model != "first":
        return _refine_auto(record, original, before, goal, cancel_event, progress)
    if original.delay/original.dt > 30:
        return blocked("当前时延超过 ARX 30 个采样周期的搜索范围，请先核对时间尺度或单独辨识。")
    notify("identification")
    try:
        identification = identify_model(before.t, before.real_u, before.real_y, method="arx",
            max_delay=min(30, max(10, math.ceil(original.delay/original.dt)+3)), cancel_event=cancel_event)
    except (ValueError, OverflowError) as exc:
        return blocked(str(exc))
    _cancel(cancel_event)
    if getattr(identification, "model_kind", None) != "first":
        return blocked("本次拟合没有得到可用于局部微调的一阶对象。")
    # Existing recommendation supplies its quality gates and a model-based seed.
    # Its synthetic step is not the final optimization target below.
    try:
        model_offset = _number(identification.offset, "新模型输出偏置")
        target = max((r-model_offset for r in before.r), key=abs)
        if abs(target) <= 1e-9:
            return blocked("参考接近零输入工作点，没有适合比较的非零任务幅值。")
        if max(abs(r-model_offset) for r in before.r) > identification.gain*original.limit*(1+1e-9):
            return blocked("参考目标超出重辨识模型和当前执行限幅的稳态可达范围。")
        if before.stats["duration"] < 4*identification.tau+2*identification.delay:
            return blocked("记录窗口短于约 4τ+2L，请补充完整过渡及尾段数据。")
        seed_base = replace(original, target=target, noise=0., disturbance=0.)
        seed = recommend_controller(identification, seed_base, goal, cancel_event,
                                   lambda row: notify("seed", **{key: row[key] for key in ("tested", "total", "best_score", "failed")}))
    except SimulationCancelled:
        raise
    except (ValueError, OverflowError, TypeError) as exc:
        return blocked(str(exc))
    updated = replace(original, gain=identification.gain, tau=identification.tau, delay=identification.delay)
    try:
        before = compare_recording(before.t, before.r, before.real_y, before.real_u, updated, model_offset,
                                   record.get("initial_rate"), cancel_event, before.source)
        baseline_score = _trajectory_score(before, goal)
    except (ValueError, OverflowError) as exc:
        return blocked("更新模型的原参数闭环不能可靠评价："+str(exc))
    candidates, seen = [updated], {(updated.kp, updated.ki, updated.kd)}

    def add(kp, ki, kd):
        values = [max(.5*getattr(original, key), min(1.5*getattr(original, key), value, 10000.))
                  if getattr(original, key) else 0. for key, value in zip(("kp", "ki", "kd"), (kp, ki, kd))]
        signature = tuple(values)
        if signature not in seen:
            seen.add(signature)
            candidates.append(replace(updated, kp=values[0], ki=values[1], kd=values[2]).validate())

    add(seed.config.kp, seed.config.ki, seed.config.kd)
    for p in (.5, .75, 1., 1.25, 1.5):
        for i in (.5, .75, 1., 1.25, 1.5):
            for d in ((.5, 1., 1.5) if original.kd else (1.,)):
                add(original.kp*p, original.ki*i, original.kd*d)
    budget = min(77, max(9, 180000//len(before.t)))
    if len(candidates) > budget:
        # Preserve original and clipped seed; deterministic coverage for the rest.
        indices = sorted({0, 1} | {round(i*(len(candidates)-1)/(budget-2)) for i in range(budget-1)})
        candidates = [candidates[i] for i in indices[:budget]]
    best, best_score, tested, failed = before, baseline_score, 1, 0
    notify("search", tested, len(candidates), best_score, failed)
    for candidate in candidates[1:]:
        _cancel(cancel_event)
        try:
            review = compare_recording(before.t, before.r, before.real_y, before.real_u, candidate, model_offset,
                                       record.get("initial_rate"), cancel_event, before.source)
            score = _trajectory_score(review, goal)
            if score < best_score-1e-12:
                best, best_score = review, score
        except SimulationCancelled:
            raise
        except (ValueError, OverflowError):
            failed += 1
        tested += 1
        notify("search", tested, len(candidates), best_score, failed)
    changed = {key: 100*(getattr(best.config, key)/getattr(original, key)-1) if getattr(original, key) else 0.
               for key in ("kp", "ki", "kd")}
    status = "recommended" if best_score < baseline_score-1e-12 else "unchanged"
    reason = "在本记录参考轨迹和更新模型上发现分数更低的局部候选。" if status == "recommended" else "本次有限局部搜索未发现更低分候选，保留原增益。"
    warnings += ["每个原非零 PID 增益限制在原值的 0.5～1.5 倍；原零增益保持零，滤波、抗饱和和限幅设置不变。",
                 "有限候选中的低分不代表全局最优、抗不确定性保证或真实装置改善；请导出后重新采集同任务记录验证。"]
    explanation = (reason+f" 共评价 {tested} 组局部参数，跳过 {failed} 组无法评价参数。"
                   "原参数与候选都在重辨识模型上，按同一参考轨迹、采样时刻和实测初值回放。"
                   "评分包括无量纲跟踪误差、尾段误差、超调/轨迹包络外偏离、饱和、执行量变化和用力。"
                   "连续变化参考不套用经典阶跃超调，低超调目标改为限制输出超出整条参考包络。")
    _cancel(cancel_event)
    return RefinementResult(status, reason, copy.deepcopy(best.config), before, best, identification, changed,
                            baseline_score, best_score, tested, goal, explanation, warnings)
