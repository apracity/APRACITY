"""Small, auditable hypotheses from raw recordings; no probability or tuning.

Rules describe what was actually observed and the next discriminating experiment.
They do not infer hardware resonance, aliasing, windup or a suitable gain from one
ambiguous trace, and never change parameters or connect to hardware.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, is_dataclass, asdict
import math

import numpy as np

from controllab.core.acquisition_health import analyze_acquisition, _array, _cancel, _spectrum
from controllab.core.control_core import Config


@dataclass
class DiagnosisItem:
    code: str
    title: str
    severity: str
    evidence: list[str]
    verify: list[str]
    next_experiment: list[str]


@dataclass
class DiagnosisResult:
    items: list[DiagnosisItem]
    stats: dict
    warnings: list[str]
    explanation: str


def _stats(result, name):
    if result is None:
        return None
    if is_dataclass(result):
        result = asdict(result)
    if not isinstance(result, dict):
        raise ValueError(f"{name} 应为分析结果或其 JSON 字典。")
    stats = result.get("stats", result)
    if not isinstance(stats, dict):
        raise ValueError(f"{name}.stats 应为字典。")
    return stats


def _longest(mask, gaps):
    run = longest = 0.
    for on, gap in zip(mask[:-1], gaps):
        run = run+float(gap) if on else 0.
        longest = max(longest, run)
    return longest


def diagnose_recording(t, r, y, u, config, frequency=None, timing=None, cancel_event=None):
    """Return at most three evidence-ordered hypotheses from unmodified data.

    Optional timing/frequency results provide context, never override raw sample
    evidence.  A current Config is an asserted comparison setting, not proof of
    what firmware used; this distinction is explicit in every limit/Ts rule.
    """
    if not isinstance(config, Config):
        raise ValueError("config 应为 Config 控制参数。")
    c = deepcopy(config).validate()
    times, ys = _array(t, "时间 t"), _array(y, "输出 y")
    refs, us = _array(r, "参考 r", optional=True), _array(u, "输入 u", optional=True)
    # Recompute raw timing rather than trust a stale optional report.
    health = analyze_acquisition(times, ys, u=None, r=refs, declared_dt=c.dt, cancel_event=cancel_event)
    if us is not None and len(us) != len(times):
        raise ValueError("实际输入 u 应与 t 等长。")
    supplied_timing, frequency_stats = _stats(timing, "timing"), _stats(frequency, "frequency")
    n = len(times)
    hs = health.stats
    stats = {"sample_count": n, "duration": hs["duration"], "timestamps_valid": hs["timestamps_valid"],
             "timing_recomputed_from_raw": True, "frequency_context_supplied": frequency_stats is not None,
             "saturation_fraction": None, "longest_saturation_s": None,
             "input_over_configured_limit_fraction": None, "opposing_push_fraction": None,
             "tracking_rmse": None, "oscillation_frequency_hz": None,
             "oscillation_band_energy_ratio": None, "quantization_step_hint": None,
             "quantization_unique_levels": None}
    warnings = ["以下为按原始记录证据排序的待验证假设，不是故障概率，也不自动给控制增益。",
                "当前软件 Config 不等于实机已部署参数；请先确认采样周期、单位、限幅与实机记录对应。"]
    candidates = []
    def add(priority, code, title, severity, evidence, verify, next_experiment):
        candidates.append((priority, DiagnosisItem(code, title, severity, evidence, verify, next_experiment)))
    if not hs["timestamps_valid"]:
        add(0, "invalid_timestamps", "先修复重复或倒序时间戳", "error",
            [f"原始时间戳重复 {hs['duplicate_timestamp_count']} 处、倒序 {hs['backward_timestamp_count']} 处；未排序或补点。"],
            ["核对字段是设备采样时间，检查毫秒分辨率是否足够、设备重启与日志拼接。"],
            ["重新记录连续单次实验，保留设备序号与更高分辨率时间戳，再做辨识和控制对比。"])
        return DiagnosisResult([candidates[0][1]], stats, warnings,
                               "时间轴无效时停止频谱、相关、动态和控制诊断；原始数据仍保留用于排查。")
    gaps = np.diff(times)
    mismatch = abs(hs["dt_ratio"]-1) > .01
    jitter = hs["jitter_cv"] > .01 or hs["max_relative_jitter"] > .1
    if mismatch or jitter:
        evidence = []
        if mismatch:
            evidence.append(f"记录中位周期 {hs['median_dt']:.6g} s，当前配置 Ts={c.dt:.6g} s，比值 {hs['dt_ratio']:.4g}。")
        if jitter:
            evidence.append(f"间隔变异系数 {100*hs['jitter_cv']:.3g}%，最大间隔 {hs['max_gap']:.6g} s；未插值。")
        add(10, "timing_mismatch", "先确认记录时基与实机控制周期", "warning", evidence,
            ["分别核对控制中断周期、遥测发送周期、设备时间单位；PC 到达抖动不能当控制采样抖动。"],
            ["设备端同时记录采样序号和采样时间；保持现有控制参数，采集一段定时记录再比较。"])
    if supplied_timing is not None:
        missing = supplied_timing.get("sequence_missing_count")
        if isinstance(missing, (int, float)) and not isinstance(missing, bool) and math.isfinite(missing) and missing > 0:
            warnings.append(f"附带时序结果报告当前窗口缺失 {missing:g} 个序号；请核对它与本次原始记录确为同一窗口。")
    _cancel(cancel_event)
    if us is not None:
        over = np.abs(us) > 1.02*c.limit
        stats["input_over_configured_limit_fraction"] = float(np.mean(over))
        if float(np.mean(over)) >= .01:
            add(15, "configured_limit_mismatch", "实际输入超出当前设置限幅，先核对参数与单位", "warning",
                [f"{100*np.mean(over):.3g}% 输入样本绝对值大于当前限幅 {c.limit:g} 的 1.02 倍。"],
                ["核对 u 是限幅前命令还是执行器实际输入，确认单位换算、实机限幅及已部署参数。"],
                ["保持当前控制，重采限幅后实际输入并记录部署参数，再作饱和诊断。"])
        else:
            saturated = np.abs(us) >= .98*c.limit
            fraction = float(np.sum(gaps*saturated[:-1])/np.sum(gaps))
            longest = _longest(saturated, gaps)
            stats.update(saturation_fraction=fraction, longest_saturation_s=longest)
            if fraction >= .15 and longest >= max(3*hs["median_dt"], .05):
                evidence = [f"实际输入接近当前配置限幅（≥98%）的记录时长占 {100*fraction:.3g}%，最长连续 {longest:.4g} s。"]
                if refs is not None:
                    error = refs-ys
                    threshold = max(1e-9, .01*float(np.ptp(np.concatenate((refs, ys)))))
                    opposing = (error*us < 0) & (np.abs(error) > threshold)
                    fraction_opposing = float(np.sum(gaps*opposing[:-1])/np.sum(gaps))
                    stats["opposing_push_fraction"] = fraction_opposing
                    if fraction_opposing >= .05:
                        evidence.append(f"另有 {100*fraction_opposing:.3g}% 时长出现误差与输入异号；偏置、前馈、积分或执行器动态都可能造成此现象。")
                add(20, "sustained_limit_contact", "输入长时间接近限幅，先确认是否受执行能力限制", "warning", evidence,
                    ["核对实机限幅与 u 单位；确认参考是否可达、限幅后反馈和抗积分饱和是否实际启用。",
                     "仅凭非零输入或反向误差不能证明积分累积：对象可能需要保持力或有外扰。"],
                    ["使用幅值更小且可达的参考，保持其余参数，比较饱和时长与误差恢复；同时记录限幅前后输入。"])
    if n < 64:
        add(25, "insufficient_data", "记录较短，先补足连续实验数据", "info",
            [f"当前只有 {n} 点、时长 {hs['duration']:.4g} s；没有据此判断持续振荡、量化或故障来源。"],
            ["确认完整记录包含阶跃前稳态、过渡过程与阶跃后稳定观察区间。"],
            ["在已有安全幅值和限幅内重复小阶跃，记录 r、实际 u、y、采样时间与序号。"])
    if refs is not None:
        scale = max(float(np.max(np.abs(refs))), float(np.max(np.abs(ys))), 1e-12)
        errors = (refs/scale-ys/scale)
        stats["tracking_rmse"] = float(np.linalg.norm(errors)/math.sqrt(n)*scale)
        # Only a constant-reference tail; a periodic reference is not evidence
        # of autonomous oscillation. Reject strongly decaying transients.
        start = n//3
        tail_y, tail_r = ys[start:], refs[start:]
        tail_n = len(tail_y)
        fixed_reference = float(np.ptp(tail_r)) <= max(1e-10, 1e-7*scale)
        if n >= 144 and fixed_reference and not hs["irregular"]:
            tail_error = tail_r-tail_y
            spec = _spectrum(tail_error, hs["effective_fs"])
            chunks = np.array_split(tail_error/scale, 3)
            amplitudes = [float(np.std(chunk)) for chunk in chunks]
            stationary = min(amplitudes) > 1e-5 and max(amplitudes)/min(amplitudes) < 1.8
            cycles = spec["dominant_frequency_hz"]*(times[-1]-times[start]) if spec else 0.
            if spec and stationary and cycles >= 4 and spec["dominant_band_energy_ratio"] >= .55:
                freq = spec["dominant_frequency_hz"]
                stats.update(oscillation_frequency_hz=freq, oscillation_band_energy_ratio=spec["dominant_band_energy_ratio"])
                add(30, "persistent_tracking_oscillation", "固定参考下出现持续窄带跟踪误差", "warning",
                    [f"记录后 2/3 的参考近似不变，误差主谱峰 {freq:.4g} Hz，峰及邻近频格占能量 {100*spec['dominant_band_energy_ratio']:.3g}%。",
                     f"观察到约 {cycles:.3g} 个周期，三个连续区间的波动未明显衰减。"],
                    ["分别查看原始 y、实际 u 和传感器：周期性外扰、控制振荡与测量干扰都可能产生谱峰。",
                     "该谱峰不能单独证明机械共振、混叠或应增加积分。"],
                    ["保持参数与采样周期，先缩小参考阶跃并重复记录；比较同一频率是否仍出现，再单独排查传感器与外扰。"])
    if n >= 64:
        # Exact plateaus and a level lattice are clues to precision/quantization,
        # not proof of ADC resolution or a nonlinear limit cycle.
        levels = np.unique(ys)
        if 4 <= len(levels) <= min(64, n//4):
            steps = np.diff(levels)
            step = float(np.median(steps))
            scale_y = max(float(np.max(np.abs(ys))), 1e-12)
            repeats = float(np.mean(np.diff(ys) == 0))
            if step > 1e-8*scale_y and repeats >= .2:
                lattice = (levels-levels[0])/step
                matches = float(np.mean(np.abs(lattice-np.round(lattice)) <= .001))
                if matches >= .95:
                    stats.update(quantization_step_hint=step, quantization_unique_levels=len(levels))
                    add(45, "discrete_level_hint", "输出存在重复阶梯，核对测量与导出精度", "info",
                        [f"原始 y 有 {len(levels)} 个离散水平，重复相邻值占 {100*repeats:.3g}%，水平间距线索约 {step:.5g}（y 的原单位）。"],
                        ["检查 ADC/编码器分辨率、固件换算、显示舍入及 CSV 小数位；保持原始整数计数用于对照。",
                         "离散阶梯不等于极限环，也不能仅凭此确定传感器位数。"],
                        ["同步导出未舍入原始计数与换算值；保持控制参数，比较同一缓慢变化区间。"])
    if refs is None or us is None:
        missing = "、".join(name for name, value in (("参考 r", refs), ("实际输入 u", us)) if value is None)
        add(40, "missing_channels", "补齐参考与实际输入后再判定控制问题", "info",
            [f"本记录缺少 {missing}；不能从 y 单独判断跟踪、限幅或控制器作用。"],
            ["检查采集列映射，u 应是限幅后实际施加输入，r 应是同步参考。"],
            ["下一次同时采集 t、r、u、y 和设备序号，保留原始单位。"])
    _cancel(cancel_event)
    items = [item for _, item in sorted(candidates, key=lambda entry: entry[0])[:3]]
    if not items:
        warnings.append("当前规则未发现足够强的异常证据；这不表示闭环已经稳定、模型正确或设备没有问题。")
    return DiagnosisResult(items, stats, warnings,
                           "最多显示三项，按时序/参数核对、限幅、持续波动等可验证证据排序；不使用故障概率，不自动改参数。")
