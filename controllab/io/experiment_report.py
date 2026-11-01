"""Self-contained HTML evidence report for the local control laboratory.

Pure functions only: this module imports no Tk, opens no device and changes no
controller parameter.  It restates what was actually simulated or recorded,
keeps the evidence boundary explicit, and renders every chart as inline SVG so
one HTML file can be archived or attached to a lab note.

The report deliberately does not turn a nominal linear analysis into a hardware
claim.  Frequency results are labelled with their method (sampled PID, cascade,
state feedback) and every section keeps its warnings.
"""
from __future__ import annotations

import copy
import html
import json
import math
from dataclasses import asdict, is_dataclass
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

from controllab.core.control_core import CONTROLLERS, MODELS, OBSERVERS, SIGNALS, metrics as compute_metrics

REPORT_SCHEMA = 1

PALETTE = {
    "bg": "#eef0e6", "card": "#fbfbf4", "ink": "#252a25", "muted": "#596052",
    "line": "#c3c8b8", "accent": "#dfe62f", "blue": "#335f74", "orange": "#9d632c",
    "green": "#3f7657", "purple": "#775274", "red": "#a33a32", "grid": "#dfe3d4",
}

FIELD_LABELS = {
    "controller": "控制器", "model": "对象模型", "signal": "输入信号",
    "gain": "对象增益 K", "tau": "时间常数 τ / s", "wn": "固有频率 ωn / rad·s⁻¹",
    "zeta": "阻尼比 ζ", "kp": "Kp", "ki": "Ki", "kd": "Kd",
    "tf": "微分滤波时间 Tf / s", "dt": "采样周期 Ts / s", "duration": "仿真时长 / s",
    "target": "目标值", "frequency": "信号频率 / Hz", "limit": "输出限幅 ±U",
    "delay": "执行时延 / s", "noise": "测量噪声 σ", "disturbance": "扰动幅值",
    "disturb_at": "扰动时刻 / s", "antiwindup": "抗积分饱和", "cascade": "串级控制",
    "b": "设定值权重 b（P 通路）", "c": "设定值权重 c（D 通路）",
    "integral_separation": "积分分离阈值 ε",
    "inner_kp": "内环 Kp", "inner_ki": "内环 Ki", "rate_limit": "内环输出限幅",
    "qy": "Qy（输出权重）", "qv": "Qv（速度权重）", "effort": "R（控制代价）",
    "horizon": "预测步数 N", "smoothness": "Δu 平滑权重",
    "observer": "速度估计", "observer_pole_factor": "观测器极点倍数",
    "observer_q": "观测器 Q", "observer_r": "观测器 R",
    "measurement_tf": "完整测量低通时间常数 / s", "measurement_quantum": "测量量化步长",
}

FREQ_LABELS = {
    "phase_margin_deg": "相位裕度 PM / °", "gain_margin_db": "增益裕度 GM / dB",
    "bandwidth_hz": "闭环带宽 / Hz", "fs_over_bandwidth": "采样频率 / 带宽",
    "ms": "灵敏度峰值 Ms", "ms_frequency_hz": "Ms 频率 / Hz",
    "spectral_radius": "闭环极点最大模", "delay_phase_at_crossover_deg": "交越处延迟相位 / °",
    "delay_s": "执行时延 / s", "fs_hz": "采样频率 / Hz", "nyquist_hz": "Nyquist / Hz",
    "gain_crossover_hz": "增益交越 / Hz", "phase_crossover_hz": "相位交越 / Hz",
    "closed_loop_stable": "名义闭环稳定", "pole_status": "极点检查",
    "loop_label": "回路定义", "dc_tracking_gain": "直流跟踪增益",
    "measurement_tf": "完整测量低通时间常数 / s", "measurement_quantum": "测量量化步长",
    "measurement_phase_at_crossover_deg": "交越处测量低通相移 / °",
}

HEALTH_LABELS = {
    "effective_fs": "有效采样率 / Hz", "mean_dt": "平均间隔 / s",
    "jitter_cv": "间隔变异系数 / %", "max_gap": "最大间隔 / s",
    "sampling_ratio": "采样率 / 带宽", "sample_count": "样本数", "duration": "时长 / s",
    "timestamps_valid": "时间戳有效", "missing_seq": "序号缺失",
    "duplicate_timestamps": "重复时间戳", "backward_time": "倒序时间戳",
    "seq_status": "序号检查", "delay_s": "相关峰延迟 / s",
    "high_band_ratio": "高频能量占比", "quantization_step_hint": "量化步长提示",
}

METHOD_LABELS = {
    "pid": "PID / 串级（采样实现）", "cascade": "串级位置外环（速度内环已闭合）",
    "lqr_state_feedback": "LQR 状态反馈", "mpc_terminal_lqr": "MPC（终端 LQR 参照）",
}


def _plain(value):
    if is_dataclass(value):
        return _plain(asdict(value))
    if isinstance(value, dict):
        return {str(key): _plain(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(item) for item in value]
    return value


def _finite(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _fmt(value, digits=4, suffix=""):
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, str):
        return value
    number = _finite(value)
    if number is None:
        return "—"
    if number == 0:
        text = "0"
    elif abs(number) >= 1e5 or abs(number) < 1e-3:
        text = f"{number:.3e}"
    else:
        text = f"{number:.{digits}g}"
    return text + suffix


def _esc(value):
    return html.escape(str(value), quote=True)


def _json_safe(value):
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, (int, float)):
        return value if math.isfinite(float(value)) else None
    if isinstance(value, complex):
        return [_json_safe(value.real), _json_safe(value.imag)]
    return str(value)


def _complex(value):
    if isinstance(value, complex):
        return value
    if isinstance(value, (list, tuple)) and len(value) == 2:
        real, imag = _finite(value[0]), _finite(value[1])
        return None if real is None or imag is None else complex(real, imag)
    if isinstance(value, str):
        try:
            parsed = complex(value.replace("i", "j"))
        except ValueError:
            return None
        return parsed if math.isfinite(parsed.real) and math.isfinite(parsed.imag) else None
    return None


def report_filename(prefix="实验报告"):
    return f"{prefix}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.html"


def _trace_payload(trace):
    if trace is None:
        return None
    raw = _plain(trace)
    if not isinstance(raw, dict):
        return None
    series = {}
    for key in ("t", "r", "y", "u", "measured", "rate"):
        values = raw.get(key)
        if values is None:
            series[key] = None
            continue
        if not isinstance(values, (list, tuple)):
            raise ValueError(f"波形 {key} 必须是一维序列。")
        series[key] = [_finite(item) for item in values]
    lengths = [len(series[key]) for key in ("t", "r", "y", "u")
               if series[key] is not None and len(series[key]) > 0]
    count = min(lengths) if lengths else 0
    if count == 0:
        return {"t": [], "r": [], "y": [], "u": [], "measured": None, "rate": None,
                "label": str(raw.get("label", "当前响应")), "controller_info": str(raw.get("controller_info", "")),
                "points": 0, "duration": 0.0}
    for key, values in series.items():
        if values is not None:
            series[key] = values[:count]
    times = [value for value in series["t"] if value is not None]
    return {"t": series["t"], "r": series["r"] or [0.0]*count,
            "y": series["y"] or [0.0]*count, "u": series["u"] or [0.0]*count,
            "measured": series["measured"], "rate": series["rate"],
            "label": str(raw.get("label", "当前响应")),
            "controller_info": str(raw.get("controller_info", "")),
            "points": count, "duration": (max(times)-min(times)) if len(times) > 1 else 0.0}


def _metadata(config, trace, source):
    source = dict(source or {})
    source.setdefault("name", (trace or {}).get("label", "当前仿真") if trace else "未命名")
    source.setdefault("kind", "本地数据")
    return source


def _frequency_caveats(config, frequency):
    """Describe only the implementation markers actually present in a snapshot.

    Config alone cannot upgrade an old ideal-feedback or unweighted result into
    evidence for the current weighted/observer implementation. Keep that raw
    snapshot intact and state when its analysis basis must be refreshed.
    """
    stats = frequency.get("stats", {}) if isinstance(frequency, dict) else {}
    stats = stats if isinstance(stats, dict) else {}
    controller, observer = config.get("controller", "pid"), config.get("observer", "off")
    basis, status = stats.get("pole_basis"), stats.get("pole_status")
    caveats = []
    if controller == "pid":
        b, d_weight, separation = (config.get("b", 1.), config.get("c", 0.), config.get("integral_separation", 0.))
        weights = stats.get("reference_weights")
        current_basis = (isinstance(weights, dict) and weights.get("b") == b and weights.get("c") == d_weight
                         and stats.get("linearization_basis") == "unsaturated_integrator_active"
                         and stats.get("integral_separation_threshold") == separation
                         and status in ("computed", "state_limit"))
        if current_basis:
            caveats.append("当前频域快照已包含参考通路 Cr=b·Kp+I+c·D，跟踪频响与可定义的跟踪带宽反映 b/c；"
                           "测量反馈 Cy=Kp+I+D 及经典返回比不随设定值权重改变，因此其增益/相位裕度不因 b/c 而改变。")
            if _finite(separation) is not None and separation > 0:
                caveats.append("积分分离 ε 的频域结果仅对应积分开启时、未饱和的局部线性化；"
                               "误差超阈值后积分冻结的切换未纳入线性频响，不构成非线性全局稳定保证。")
        elif b != 1. or d_weight != 0. or (_finite(separation) is not None and separation > 0):
            caveats.append("配置含设定值权重或积分分离，但当前频域快照缺少或不匹配这些权重与局部线性化标记；"
                           "不能确认所列跟踪带宽已覆盖当前设置，请重新分析。时域与原频域快照按各自出处保留。")
        if observer not in (None, "off"):
            caveats.append("当前 PID/串级不使用 LQR/MPC 的速度观测器设置；不能据 observer 配置声称频域已包含观测器。")
    elif controller == "mpc":
        if basis == "terminal_lqr_without_delay" and status == "terminal_reference_only":
            caveats.append("当前 MPC 频域快照仅为无执行时延的终端 LQR 理想设计参考，不代表有限预测窗、Δu 代价、"
                           "观测器或受约束 MPC 的实际闭环极点、跟踪带宽及稳定保证。")
        else:
            caveats.append("MPC 的当前频域快照缺少终端设计参考的分析标记，不能确认其覆盖范围；"
                           "即使提供终端 LQR 极点，也不能据此断言受约束 MPC 的实际闭环稳定。")
    elif controller == "lqr" and observer == "luenberger":
        if basis == "actual_luenberger_previous_posterior_velocity_and_delay" and status == "computed":
            caveats.append("当前 Luenberger 频域快照已按对象、观测器预测状态、上一拍后验速度反馈和执行时延的完整增广模型"
                           "计算名义闭环极点与跟踪频响；跟踪带宽只在严格名义稳定且有可定义交越时报告，仍不是硬件稳定证明。")
        elif basis == "actual_luenberger_previous_posterior_velocity_and_delay" and status == "state_limit":
            caveats.append("当前 Luenberger 快照采用完整观测器与一拍反馈的模型口径，但执行时延增广状态超过上限；"
                           "实际闭环极点、稳定性和具有稳定意义的跟踪带宽未完成分析。")
        else:
            caveats.append("配置开启 Luenberger，但当前频域快照未确认已覆盖观测器、上一拍后验速度及执行时延；"
                           "旧理想状态反馈结果不能当作该实现的实际极点或跟踪带宽，请重新分析。")
    elif controller == "lqr" and observer == "kalman":
        if basis == "unknown_kalman_startup_time_varying" and status == "time_varying_observer_not_analyzed":
            caveats.append("Kalman 从初始协方差逐拍更新，启动增益时变；当前频域快照的实际闭环极点、跟踪带宽与稳定性未知，"
                           "所保留理想 LQR 设计极点仅作参考，不能冒充 Kalman 启动闭环证明。")
        else:
            caveats.append("配置开启 Kalman，但当前频域快照未标明启动时变分析边界；"
                           "旧理想状态反馈或稳态观测器结果不能当作实际启动闭环证明，请重新分析。")
    return caveats


def build_report(*, config, trace=None, metrics=None, frequency=None, health=None,
                 diagnosis=None, review=None, source=None, generated_at=None, note=""):
    """Assemble the report payload.  Inputs may be dataclasses, dicts or None."""
    if config is None:
        raise ValueError("报告需要一组控制参数。")
    config_data = _plain(config)
    if not isinstance(config_data, dict):
        raise ValueError("控制参数应为 Config 或字典。")
    trace_data = _trace_payload(trace)
    if metrics is None and trace_data is not None and trace_data["points"]:
        view = SimpleNamespace(t=trace_data["t"], r=trace_data["r"], y=trace_data["y"], u=trace_data["u"],
                               measured=trace_data["measured"], rate=trace_data["rate"])
        metrics = compute_metrics(view, _finite(config_data.get("limit")))
    metrics_data = _plain(metrics) if metrics is not None else None
    frequency_data = _plain(frequency) if frequency is not None else None
    health_data = _plain(health) if health is not None else None
    diagnosis_data = _plain(diagnosis) if diagnosis is not None else None
    review_data = _plain(review) if review is not None else None

    report = {
        "schema": REPORT_SCHEMA,
        "generated_at": generated_at or datetime.now(timezone.utc).isoformat(),
        "title": "经典控制实验室 · 实验报告",
        "note": str(note or ""),
        "source": _metadata(config_data, trace_data, source),
        "config": config_data,
        "trace": trace_data,
        "metrics": metrics_data,
        "frequency": frequency_data,
        "health": health_data,
        "diagnosis": diagnosis_data,
        "review": review_data,
    }
    report["summary"] = _summary(report)
    report["caveats"] = [
        "本报告由本地源码生成；仿真结果不是实机记录，报告中的参数也没有写入设备。",
        "频域结论是名义线性模型（含采样实现与执行时延）的结果，不包含饱和、条件积分、噪声与未建模动态。",
        "采集体检是对固定快照的计算；继续采集或修改参数后需要重新体检，旧快照不会自动更新。",
        "诊断条目是按原始证据排序的待验证假设，不是故障概率，也不自动给出控制增益。",
        "若包含实测数据，请自行核对单位、时间来源、执行器限幅与固件实际参数；软件中的“登记/采用”不等于已下发。",
    ]
    report["caveats"].extend(_frequency_caveats(config_data, frequency_data))
    return report


def _stat_rows(stats, labels):
    rows = []
    if not isinstance(stats, dict):
        return rows
    for key, value in stats.items():
        if key in ("gain_crossings", "phase_crossings", "inner_loop"):
            continue
        label = labels.get(key, key)
        if isinstance(value, dict):
            continue
        if isinstance(value, (list, tuple)):
            finite = [_finite(item) for item in value]
            if len(value) <= 6 and all(item is not None for item in finite):
                rows.append((label, " / ".join(_fmt(item) for item in finite)))
            continue
        if value is None or isinstance(value, (str, bool, int, float)):
            rows.append((label, _fmt(value)))
    return rows


FREQ_ORDER = (
    ("phase_margin_deg", "相位裕度 PM / °"), ("gain_margin_db", "增益裕度 GM / dB"),
    ("bandwidth_hz", "闭环带宽 / Hz"), ("fs_over_bandwidth", "采样频率 / 带宽"),
    ("ms", "灵敏度峰值 Ms"), ("spectral_radius", "闭环极点最大模"),
    ("gain_crossover_hz", "增益交越 / Hz"), ("phase_crossover_hz", "相位交越 / Hz"),
    ("delay_s", "执行时延 / s"), ("delay_phase_at_crossover_deg", "交越处延迟相位 / °"),
    ("closed_loop_stable", "名义闭环稳定"), ("pole_status", "极点检查"),
    ("pole_basis", "极点模型依据"),
    ("phase_margin_status", "相位裕度状态"), ("gain_margin_status", "增益裕度状态"),
    ("loop_label", "回路定义"),
)

FREQ_STATUS = {
    "phase_margin_status": {"finite": "已检出交越", "continuum": "连续 0 dB 交越",
                            "coverage_limited": "频段覆盖不足", "touching": "相切交越"},
    "gain_margin_status": {"finite": "已检出交越", "continuum": "连续 0 dB 交越",
                           "coverage_limited": "频段覆盖不足", "touching": "相切交越"},
    "pole_status": {"computed": "已计算", "state_limit": "时延状态超过上限",
                    "terminal_reference_only": "仅终端 LQR 参照",
                    "time_varying_observer_not_analyzed": "Kalman 启动时变未分析"},
    "pole_basis": {"actual_luenberger_previous_posterior_velocity_and_delay": "Luenberger 完整增广、一拍后验速度与执行时延",
                   "actual_delayed_discrete_state_feedback": "理想状态反馈与执行时延增广",
                   "unknown_kalman_startup_time_varying": "Kalman 启动时变，实际闭环未知",
                   "terminal_lqr_without_delay": "无时延终端 LQR 理想设计参考"},
}

SEVERITY_LABELS = {"info": "信息", "warning": "关注", "error": "错误", "ok": "正常"}
REFERENCE_LABELS = {"constant": "常值", "step": "阶跃", "sine": "正弦", "variable": "变化参考"}
INITIAL_RATE_LABELS = {"not_used": "未使用", "estimated": "由前 4 点估计", "provided": "给定"}

REVIEW_METRICS = (("overshoot", "超调量 / %"), ("rise", "上升时间 / s"),
                  ("settling", "调节时间 / s"), ("tail_error", "末段误差"),
                  ("rmse", "RMSE"), ("iae", "IAE"), ("peak_u", "峰值 |u|"),
                  ("saturation", "饱和占比 / %"))


def _freq_rows(stats):
    rows = []
    for key, label in FREQ_ORDER:
        if key not in stats:
            continue
        value = stats[key]
        if key in FREQ_STATUS:
            value = FREQ_STATUS[key].get(value, value)
        elif key == "closed_loop_stable" and value is None:
            value = "待确认"
        if value is None and key not in ("phase_margin_deg", "gain_margin_db"):
            continue
        rows.append((label, _fmt(value)))
    return rows


def _health_table(health):
    entries = health.get("rows") if isinstance(health, dict) else None
    if not entries:
        return _table(_stat_rows(health.get("stats") if isinstance(health, dict) else {}, HEALTH_LABELS))
    body = []
    for row in entries:
        value = row.get("value")
        unit = str(row.get("unit") or "")
        text = _fmt(value) + (f" {unit}" if unit else "")
        severity = str(row.get("severity") or "info")
        badge = "" if severity == "info" else (
            f'<span class="badge {_esc(severity)}">{_esc(SEVERITY_LABELS.get(severity, severity))}</span>')
        body.append(f'<tr><th>{_esc(row.get("label") or row.get("code") or "")}</th>'
                    f'<td>{_esc(text)}</td><td>{badge}</td></tr>')
    return ('<table class="kv"><thead><tr><th>项目</th><th>值</th><th>提示</th></tr></thead>'
            f'<tbody>{"".join(body)}</tbody></table>')


def _review_tables(review):
    comparison = (review or {}).get("comparison") or {}
    stats = comparison.get("stats") or {}
    summary_rows = []
    for key, label in (("sample_count", "样本数"), ("duration", "时长 / s"), ("dt", "采样周期 / s"),
                       ("reference_kind", "参考类型"), ("initial_rate_source", "初始速度来源"),
                       ("device_config_confirmed", "实机参数已核对"), ("input_exceeds_limit", "输入超过限幅")):
        if key in stats:
            value = stats[key]
            if key == "reference_kind":
                value = REFERENCE_LABELS.get(value, value)
            elif key == "initial_rate_source":
                value = INITIAL_RATE_LABELS.get(value, value)
            summary_rows.append((label, _fmt(value)))
    head = ('<table class="kv"><thead><tr><th>指标</th><th>实测</th><th>模型预测</th>'
            '</tr></thead><tbody>')
    body = []
    for key, label in REVIEW_METRICS:
        real = (stats.get("real") or {}).get(key)
        model = (stats.get("model") or {}).get(key)
        if real is None and model is None:
            continue
        body.append(f"<tr><th>{_esc(label)}</th><td>{_fmt(real)}</td><td>{_fmt(model)}</td></tr>")
    table = head + "".join(body) + "</tbody></table>" if body else ""
    return summary_rows, table


def _summary(report):
    summary = []
    metrics = report.get("metrics") or {}
    if metrics:
        parts = []
        if metrics.get("overshoot") is not None:
            parts.append(f"超调 {_fmt(metrics['overshoot'], 3)}%")
        if metrics.get("rise") is not None:
            parts.append(f"上升时间 {_fmt(metrics['rise'], 3)} s")
        if metrics.get("settling") is not None:
            parts.append(f"调节时间 {_fmt(metrics['settling'], 3)} s")
        if metrics.get("tail_error") is not None:
            parts.append(f"末段误差 {_fmt(metrics['tail_error'], 3)}")
        if parts:
            summary.append("时域：" + "，".join(parts) + "。")
    frequency = report.get("frequency") or {}
    stats = frequency.get("stats") or {}
    if stats:
        parts = []
        if stats.get("phase_margin_deg") is not None:
            parts.append(f"PM {_fmt(stats['phase_margin_deg'], 3)}°")
        if stats.get("gain_margin_db") is not None:
            parts.append(f"GM {_fmt(stats['gain_margin_db'], 3)} dB")
        if stats.get("bandwidth_hz") is not None:
            parts.append(f"带宽 {_fmt(stats['bandwidth_hz'], 3)} Hz")
        if stats.get("fs_over_bandwidth") is not None:
            parts.append(f"fs/带宽 {_fmt(stats['fs_over_bandwidth'], 3)}")
        if stats.get("closed_loop_stable") is not None:
            parts.append("名义闭环" + ("稳定" if stats["closed_loop_stable"] else "不稳定"))
        if parts:
            summary.append("频域快照：" + "，".join(parts) + "。")
    health = report.get("health") or {}
    if isinstance(health, dict) and health.get("stats"):
        hs = health["stats"]
        parts = []
        if hs.get("effective_fs") is not None:
            parts.append(f"有效采样率 {_fmt(hs['effective_fs'], 3)} Hz")
        if hs.get("jitter_cv") is not None:
            parts.append(f"间隔变异 {_fmt(hs['jitter_cv'], 3)}%")
        if hs.get("max_gap") is not None:
            parts.append(f"最大间隔 {_fmt(hs['max_gap'], 3)} s")
        if parts:
            summary.append("采集体检：" + "，".join(parts) + "。")
    diagnosis = report.get("diagnosis") or {}
    items = diagnosis.get("items") if isinstance(diagnosis, dict) else None
    if items:
        summary.append(f"诊断：{len(items)} 条待验证假设，需按证据逐项验证。")
    return summary


def _decimate(xs, ys, limit=1400):
    count = len(xs)
    if count <= limit:
        return list(zip(xs, ys))
    bucket = max(1, math.ceil(count / limit))
    output = []
    for start in range(0, count, bucket):
        indexes = list(range(start, min(start + bucket, count)))
        if len(indexes) == 1:
            output.append((xs[indexes[0]], ys[indexes[0]]))
            continue
        lowest = min(indexes, key=ys.__getitem__)
        highest = max(indexes, key=ys.__getitem__)
        for index in sorted({indexes[0], lowest, highest, indexes[-1]}):
            output.append((xs[index], ys[index]))
    return output


def _svg_line(series, *, title, x_label, y_label, log_x=False, width=900, height=250,
              include_zero=False):
    cleaned = []
    for item in series:
        xs, ys = [], []
        for x, y in zip(item.get("x") or [], item.get("y") or []):
            fx, fy = _finite(x), _finite(y)
            if fx is None or fy is None:
                continue
            if log_x and fx <= 0:
                continue
            xs.append(fx)
            ys.append(fy)
        if xs:
            cleaned.append({"name": str(item.get("name", "")), "color": str(item.get("color", PALETTE["blue"])),
                            "dash": bool(item.get("dash")), "points": _decimate(xs, ys)})
    if not cleaned:
        return '<p class="empty">无可用数据。</p>'
    left, right, top, bottom = 72, width - 20, 22, height - 42
    transformed = []
    for item in cleaned:
        keys = [math.log10(x) if log_x else x for x, _ in item["points"]]
        transformed.append((item, keys))
    all_x = [key for _, keys in transformed for key in keys]
    all_y = [value for item in cleaned for _, value in item["points"]]
    xmin, xmax = min(all_x), max(all_x)
    ymin, ymax = min(all_y), max(all_y)
    if include_zero:
        ymin, ymax = min(ymin, 0.0), max(ymax, 0.0)
    if xmax == xmin:
        xmin, xmax = xmin - 1.0, xmax + 1.0
    if ymax == ymin:
        pad = 1.0 if ymin == 0 else abs(ymin) * 0.1
        ymin, ymax = ymin - pad, ymax + pad
    pad_y = (ymax - ymin) * 0.08
    ymin, ymax = ymin - pad_y, ymax + pad_y
    def px(key):
        return left + (key - xmin) / (xmax - xmin) * (right - left)
    def py(value):
        return bottom - (value - ymin) / (ymax - ymin) * (bottom - top)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" '
             f'role="img" aria-label="{_esc(title)}" class="chart-svg">',
             f'<rect x="0" y="0" width="{width}" height="{height}" fill="{PALETTE["card"]}"/>']
    legend = " &nbsp; ".join(f'<span style="color:{item["color"]}">■ {_esc(item["name"])}</span>' for item in cleaned)
    for index in range(5):
        value = ymin + (ymax - ymin) * index / 4
        y = py(value)
        parts.append(f'<line x1="{left}" y1="{y:.1f}" x2="{right}" y2="{y:.1f}" stroke="{PALETTE["grid"]}"/>')
        parts.append(f'<text x="{left-8}" y="{y+4:.1f}" text-anchor="end" font-size="11" fill="{PALETTE["muted"]}">{_fmt(value, 3)}</text>')
    if log_x:
        low_exp, high_exp = math.ceil(xmin), math.floor(xmax)
        span = high_exp - low_exp
        if 1 <= span <= 7:
            tick_keys = [float(exponent) for exponent in range(low_exp, high_exp + 1)]
        elif 8 <= span <= 14:
            tick_keys = [float(exponent) for exponent in range(low_exp, high_exp + 1, 2)]
        else:
            tick_keys = [xmin + (xmax - xmin) * index / 4 for index in range(5)]
    else:
        tick_keys = [xmin + (xmax - xmin) * index / 4 for index in range(5)]
    for key in tick_keys:
        x = px(key)
        value = 10 ** key if log_x else key
        parts.append(f'<line x1="{x:.1f}" y1="{top}" x2="{x:.1f}" y2="{bottom}" stroke="{PALETTE["grid"]}" opacity="0.6"/>')
        parts.append(f'<text x="{x:.1f}" y="{bottom+18}" text-anchor="middle" font-size="11" fill="{PALETTE["muted"]}">{_fmt(value, 3)}</text>')
    parts.append(f'<line x1="{left}" y1="{bottom}" x2="{right}" y2="{bottom}" stroke="{PALETTE["line"]}"/>')
    parts.append(f'<line x1="{left}" y1="{top}" x2="{left}" y2="{bottom}" stroke="{PALETTE["line"]}"/>')
    for item, keys in transformed:
        points = [(px(key), py(value)) for key, (_, value) in zip(keys, item["points"])]
        if len(points) == 1:
            x, y = points[0]
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="2.5" fill="{item["color"]}"/>')
        else:
            path = " ".join(f"{x:.1f},{y:.1f}" for x, y in points)
            dash = ' stroke-dasharray="6 4"' if item["dash"] else ""
            parts.append(f'<polyline points="{path}" fill="none" stroke="{item["color"]}" stroke-width="2"{dash}/>')
    parts.append(f'<text x="{right}" y="{height-6}" text-anchor="end" font-size="11" fill="{PALETTE["muted"]}">{_esc(x_label)}</text>')
    parts.append(f'<text x="14" y="{top+4}" font-size="11" fill="{PALETTE["muted"]}">{_esc(y_label)}</text>')
    parts.append("</svg>")
    return (f'<figure class="chart"><figcaption>{_esc(title)}<span class="legend">{legend}</span></figcaption>'
            + "".join(parts) + "</figure>")


def _svg_poles_zeros(poles, zeros, title="z 平面零极点"):
    points = []
    for value in poles or []:
        parsed = _complex(value)
        if parsed is not None:
            points.append((parsed, "pole"))
    for value in zeros or []:
        parsed = _complex(value)
        if parsed is not None:
            points.append((parsed, "zero"))
    if not points:
        return '<p class="empty">无极点/零点数据。</p>'
    width, height = 420, 320
    left, top, right, bottom = 36, 18, width - 16, height - 42
    limit = max(1.0, max(abs(value) for value, _ in points) * 1.15)
    cx, cy = (left + right) / 2, (top + bottom) / 2
    scale = min(right - left, bottom - top) / (2 * limit)
    def px(value):
        return cx + value * scale
    def py(value):
        return cy - value * scale
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" class="chart-svg" role="img" aria-label="零极点图">',
             f'<rect x="0" y="0" width="{width}" height="{height}" fill="{PALETTE["card"]}"/>']
    parts.append(f'<line x1="{left}" y1="{cy}" x2="{right}" y2="{cy}" stroke="{PALETTE["line"]}"/>')
    parts.append(f'<line x1="{cx}" y1="{top}" x2="{cx}" y2="{bottom}" stroke="{PALETTE["line"]}"/>')
    parts.append(f'<circle cx="{cx}" cy="{cy}" r="{scale:.1f}" fill="none" stroke="{PALETTE["muted"]}" stroke-dasharray="4 4"/>')
    parts.append(f'<text x="{right}" y="{cy-6}" text-anchor="end" font-size="11" fill="{PALETTE["muted"]}">Re</text>')
    parts.append(f'<text x="{cx+6}" y="{top+12}" font-size="11" fill="{PALETTE["muted"]}">Im</text>')
    for value, kind in points:
        x, y = px(value.real), py(value.imag)
        if kind == "pole":
            parts.append(f'<path d="M {x-5:.1f} {y-5:.1f} L {x+5:.1f} {y+5:.1f} M {x-5:.1f} {y+5:.1f} L {x+5:.1f} {y-5:.1f}" stroke="{PALETTE["red"]}" stroke-width="2"/>')
        else:
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="4.5" fill="none" stroke="{PALETTE["blue"]}" stroke-width="2"/>')
    parts.append(f'<text x="{left}" y="{height-12}" font-size="11" fill="{PALETTE["muted"]}">虚线为单位圆 |z|=1</text>')
    parts.append("</svg>")
    legend = f'<span style="color:{PALETTE["red"]}">× 极点</span>'
    if zeros:
        legend += f' &nbsp; <span style="color:{PALETTE["blue"]}">○ 零点</span>'
    return (f'<figure class="chart"><figcaption>{_esc(title)}<span class="legend">{legend}</span>'
            f'</figcaption>{"".join(parts)}</figure>')


def _table(rows, headers=("项目", "值")):
    body = "".join(f"<tr><th>{_esc(first)}</th><td>{second}</td></tr>" for first, second in rows)
    return f'<table class="kv"><thead><tr>{"".join(f"<th>{_esc(head)}</th>" for head in headers)}</tr></thead><tbody>{body}</tbody></table>'


def _list(items, class_name="warnings"):
    if not items:
        return ""
    return f'<ul class="{class_name}">' + "".join(f"<li>{_esc(item)}</li>" for item in items) + "</ul>"


def _crossing_table(crossings, columns):
    if not crossings:
        return ""
    head = "".join(f"<th>{_esc(label)}</th>" for label in columns.values())
    rows = []
    for crossing in crossings:
        cells = []
        for key in columns:
            cells.append(f"<td>{_fmt(crossing.get(key), 4)}</td>")
        rows.append("<tr>" + "".join(cells) + "</tr>")
    return f'<table class="kv"><thead><tr>{head}</tr></thead><tbody>{"".join(rows)}</tbody></table>'


def _review_chart(review):
    comparison = (review or {}).get("comparison") or {}
    t = comparison.get("t")
    if not t:
        return ""
    series = [
        {"name": "实测 y", "color": PALETTE["blue"], "x": t, "y": comparison.get("real_y")},
        {"name": "模型预测 y", "color": PALETTE["orange"], "x": t, "y": comparison.get("model_y"), "dash": True},
    ]
    return _svg_line(series, title="实测与模型回放", x_label="t / s", y_label="输出", height=240)


def _config_value(key, value):
    if key == "controller":
        return CONTROLLERS.get(value, value)
    if key == "model":
        return MODELS.get(value, value)
    if key == "signal":
        return SIGNALS.get(value, value)
    if key == "observer":
        return OBSERVERS.get(value, value)
    return _fmt(value)


def _public_payload(report):
    data = {key: copy.deepcopy(value) for key, value in report.items() if key != "trace"}
    data["trace"] = {key: report["trace"].get(key) for key in ("label", "controller_info", "points", "duration")} if report.get("trace") else None
    frequency = data.get("frequency")
    if isinstance(frequency, dict):
        for key in ("f_hz", "magnitude_db", "phase_deg", "sensitivity_db", "closed_loop_db"):
            frequency.pop(key, None)
    review = data.get("review")
    if isinstance(review, dict):
        comparison = review.get("comparison")
        if isinstance(comparison, dict):
            for key in ("t", "r", "real_y", "model_y", "real_u", "model_u"):
                comparison.pop(key, None)
    health = data.get("health")
    if isinstance(health, dict):
        health.pop("rows", None)
    return _json_safe(data)


def render_html(report):
    """Render the report dictionary into one printable, self-contained HTML file."""
    report = _plain(report)
    source = report.get("source") or {}
    config = report.get("config") or {}
    metrics = report.get("metrics") or {}
    frequency = report.get("frequency")
    health = report.get("health")
    diagnosis = report.get("diagnosis")
    review = report.get("review")
    trace = report.get("trace")

    head = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"/>
<meta name="viewport" content="width=device-width, initial-scale=1"/>
<title>{_esc(report.get("title", "实验报告"))}</title>
<style>
:root{{color-scheme:light}}
*{{box-sizing:border-box}}
body{{margin:0;padding:28px;background:{PALETTE["bg"]};color:{PALETTE["ink"]};
font-family:"Microsoft YaHei UI","Segoe UI",sans-serif;line-height:1.55}}
main{{max-width:1120px;margin:0 auto}}
header{{border-left:8px solid {PALETTE["accent"]};padding:6px 0 6px 18px;margin-bottom:18px}}
h1{{font-size:26px;margin:0 0 6px}}
h2{{font-size:19px;margin:28px 0 10px;border-bottom:1px solid {PALETTE["line"]};padding-bottom:6px}}
h3{{font-size:15px;margin:18px 0 8px}}
.sub{{color:{PALETTE["muted"]};font-size:13px}}
.card{{background:{PALETTE["card"]};border:1px solid {PALETTE["line"]};border-radius:8px;padding:14px 16px;margin:10px 0}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:10px;margin:10px 0}}
.grid2{{display:grid;grid-template-columns:repeat(auto-fit,minmax(340px,1fr));gap:10px;margin:10px 0}}
.metric{{background:{PALETTE["card"]};border:1px solid {PALETTE["line"]};border-radius:8px;padding:10px 12px}}
.metric .label{{font-size:12px;color:{PALETTE["muted"]}}}
.metric .value{{font-size:22px;font-family:Consolas,monospace;margin-top:4px}}
table.kv{{width:100%;border-collapse:collapse;font-size:13px;margin:8px 0}}
table.kv th,table.kv td{{border-bottom:1px solid {PALETTE["grid"]};padding:5px 8px;text-align:left;vertical-align:top}}
table.kv th{{font-weight:600;color:{PALETTE["muted"]};white-space:nowrap}}
table.kv thead th{{color:{PALETTE["ink"]};background:{PALETTE["bg"]}}}
.chart{{background:{PALETTE["card"]};border:1px solid {PALETTE["line"]};border-radius:8px;padding:10px;margin:12px 0}}
.chart figcaption{{font-size:14px;font-weight:600;margin:2px 4px 8px}}
.chart .legend{{float:right;font-weight:400;font-size:12px}}
.chart-svg{{width:100%;height:auto;display:block}}
.warnings{{color:{PALETTE["red"]};font-size:13px;padding-left:20px}}
ul{{margin:6px 0;padding-left:22px}}
.empty{{color:{PALETTE["muted"]};font-size:13px}}
.badge{{display:inline-block;padding:2px 8px;border-radius:10px;font-size:12px;border:1px solid {PALETTE["line"]}}}
.badge.info{{color:{PALETTE["muted"]}}}
.badge.warning{{color:{PALETTE["orange"]};border-color:{PALETTE["orange"]}}}
.badge.error{{color:{PALETTE["red"]};border-color:{PALETTE["red"]}}}
.verdict{{font-size:14px;background:{PALETTE["card"]};border-left:4px solid {PALETTE["accent"]};padding:10px 14px;margin:10px 0}}
details{{margin:12px 0}} summary{{cursor:pointer;color:{PALETTE["blue"]}}}
pre{{white-space:pre-wrap;word-break:break-word;font-size:11px;background:{PALETTE["card"]};border:1px solid {PALETTE["line"]};padding:10px;border-radius:6px}}
footer{{margin-top:28px;color:{PALETTE["muted"]};font-size:12px;border-top:1px solid {PALETTE["line"]};padding-top:10px}}
@media print{{body{{padding:0;background:#fff}} .card,.chart,.metric{{break-inside:avoid}} details{{display:none}}}}
</style></head><body><main>
<header><h1>{_esc(report.get("title", "实验报告"))}</h1>
<div class="sub">来源：{_esc(source.get("name", "未命名"))} · {_esc(source.get("kind", ""))} · 生成时间 {_esc(report.get("generated_at", ""))}</div>
{('<div class="sub">' + _esc(report.get("note")) + "</div>") if report.get("note") else ""}
</header>"""

    parts = [head]

    if report.get("summary"):
        parts.append('<div class="verdict">' + "<br>".join(_esc(line) for line in report["summary"]) + "</div>")

    section = [0]
    def heading(title):
        section[0] += 1
        return f"<h2>{section[0]}. {_esc(title)}</h2>"

    parts.append(heading("控制参数"))
    config_rows = []
    for key, value in config.items():
        config_rows.append((FIELD_LABELS.get(key, key), _esc(_config_value(key, value))))
    parts.append(_table(config_rows))

    parts.append(heading("时域结果"))
    if metrics:
        cards = [("超调量", _fmt(metrics.get("overshoot"), 3, "%")),
                 ("上升时间", _fmt(metrics.get("rise"), 3, " s")),
                 ("调节时间 ±2%", _fmt(metrics.get("settling"), 3, " s")),
                 ("末段平均误差", _fmt(metrics.get("tail_error"), 3)),
                 ("RMSE", _fmt(metrics.get("rmse"), 3)),
                 ("IAE", _fmt(metrics.get("iae"), 3)),
                 ("峰值 |u|", _fmt(metrics.get("peak_u"), 3)),
                 ("饱和占比", _fmt(metrics.get("saturation"), 3, "%"))]
        parts.append('<div class="grid">' + "".join(
            f'<div class="metric"><div class="label">{_esc(label)}</div><div class="value">{value}</div></div>'
            for label, value in cards) + "</div>")
    else:
        parts.append('<p class="empty">没有时域指标。请先运行仿真。</p>')
    if trace and trace.get("points"):
        series = [{"name": "目标 r", "color": PALETTE["orange"], "x": trace["t"], "y": trace["r"], "dash": True},
                  {"name": "输出 y", "color": PALETTE["blue"], "x": trace["t"], "y": trace["y"]}]
        if trace.get("measured") and config.get("noise"):
            series.insert(1, {"name": "测量值", "color": PALETTE["muted"], "x": trace["t"], "y": trace["measured"]})
        parts.append(_svg_line(series, title="目标与输出", x_label="t / s", y_label="输出"))
        parts.append(_svg_line([{"name": "控制量 u", "color": PALETTE["green"], "x": trace["t"], "y": trace["u"]}],
                               title="控制量", x_label="t / s", y_label="输入"))

    parts.append(heading("频域与极点"))
    if frequency:
        stats = frequency.get("stats") or {}
        method = METHOD_LABELS.get(frequency.get("method"), frequency.get("method", ""))
        stable = stats.get("closed_loop_stable")
        verdict = "名义闭环稳定" if stable is True else "名义闭环不稳定" if stable is False else "名义稳定性待确认"
        parts.append(f'<div class="verdict">频域快照所载：{_esc(verdict)}；方法：{_esc(method)}。'
                     '分析范围以快照内的模型依据和方法说明为准；缺少当前实现标记时请重新分析。</div>')
        if frequency.get("explanation"):
            parts.append('<details><summary>方法与假设</summary><p class="sub">'
                         + _esc(frequency["explanation"]) + "</p></details>")
        rows = _freq_rows(stats)
        if rows:
            parts.append(_table(rows))
        if stats.get("gain_crossings"):
            parts.append("<h3>增益交越（0 dB）</h3>")
            parts.append(_crossing_table(stats["gain_crossings"],
                                         {"frequency_hz": "频率 / Hz", "phase_deg": "相位 / °",
                                          "phase_margin_deg": "相位裕度 / °", "delay_phase_deg": "其中延迟 / °"}))
        if stats.get("phase_crossings"):
            parts.append("<h3>相位交越（−180°）</h3>")
            parts.append(_crossing_table(stats["phase_crossings"],
                                         {"frequency_hz": "频率 / Hz", "gain_db": "增益 / dB",
                                          "gain_margin_db": "增益裕度 / dB"}))
        inner = stats.get("inner_loop")
        if isinstance(inner, dict):
            parts.append("<h3>速度内环</h3>")
            inner_rows = _freq_rows(inner)
            if inner_rows:
                parts.append(_table(inner_rows))
        if frequency.get("f_hz"):
            parts.append(_svg_line([{"name": "|L| / dB", "color": PALETTE["blue"], "x": frequency["f_hz"], "y": frequency["magnitude_db"]}],
                                   title="开环幅频", x_label="频率 / Hz（对数）", y_label="dB", log_x=True))
            parts.append(_svg_line([{"name": "∠L / °", "color": PALETTE["purple"], "x": frequency["f_hz"], "y": frequency["phase_deg"]}],
                                   title="开环相频", x_label="频率 / Hz（对数）", y_label="°", log_x=True))
            parts.append(_svg_line([{"name": "灵敏度 |S| / dB", "color": PALETTE["orange"], "x": frequency["f_hz"], "y": frequency.get("sensitivity_db") or []}],
                                   title="灵敏度", x_label="频率 / Hz（对数）", y_label="dB", log_x=True))
            parts.append('<div class="grid2">')
            parts.append(_svg_poles_zeros(frequency.get("open_loop_poles"), frequency.get("zeros"),
                                          "对象 / 回路极零点"))
            parts.append(_svg_poles_zeros(frequency.get("closed_loop_poles"), [],
                                          "闭环极点"))
            parts.append("</div>")
        parts.append(_list(frequency.get("warnings") or []))
    else:
        parts.append('<p class="empty">本报告没有频域结果。可在“04 控制调试 → 频域体检与极点”中分析当前参数。</p>')

    parts.append(heading("采集 / 时序体检"))
    if health:
        parts.append(_health_table(health))
        if health.get("explanation"):
            parts.append('<details><summary>体检口径</summary><p class="sub">'
                         + _esc(health["explanation"]) + "</p></details>")
        parts.append(_list(health.get("warnings") or []))
    else:
        parts.append('<p class="empty">本报告没有采集体检快照。可在“01 采集验证 → 采样 / 时序体检”中计算后再导出。</p>')

    if diagnosis:
        items = diagnosis.get("items") or []
        if items:
            parts.append(heading("诊断假设"))
            parts.append(_list(diagnosis.get("warnings") or []))
            for item in items:
                parts.append('<div class="card">')
                severity = str(item.get("severity", ""))
                parts.append(f'<h3>{_esc(item.get("title", ""))} '
                             f'<span class="badge {_esc(severity)}">{_esc(SEVERITY_LABELS.get(severity, severity))}</span></h3>')
                if item.get("evidence"):
                    parts.append("<b>证据</b>" + _list(item["evidence"]))
                if item.get("verify"):
                    parts.append("<b>如何验证</b>" + _list(item["verify"]))
                if item.get("next_experiment"):
                    parts.append("<b>下一轮实验</b>" + _list(item["next_experiment"]))
                parts.append("</div>")
            if diagnosis.get("explanation"):
                parts.append(f'<p class="sub">{_esc(diagnosis["explanation"])}</p>')

    if review:
        parts.append(heading("实测复盘"))
        comparison = review.get("comparison") or {}
        summary_rows, metric_table = _review_tables(review)
        if summary_rows:
            parts.append(_table(summary_rows))
        if metric_table:
            parts.append(metric_table)
        chart = _review_chart(review)
        if chart:
            parts.append(chart)
        refinement = review.get("refinement")
        if refinement:
            parts.append("<h3>局部微调建议</h3>")
            parts.append(_table([("状态", _esc(refinement.get("status", ""))),
                                 ("目标", _esc(refinement.get("goal", ""))),
                                 ("说明", _esc(refinement.get("reason", ""))),
                                 ("比较组数", _fmt(refinement.get("tested_count")))]))
            changed = refinement.get("changed_percent") or {}
            if changed:
                parts.append(_table([(key, _fmt(value, 3, "%")) for key, value in changed.items()]))
            parts.append(_list(refinement.get("warnings") or []))
        parts.append(_list(comparison.get("warnings") or []))

    parts.append(heading("证据边界"))
    parts.append(_list(report.get("caveats") or []))

    parts.append('<details><summary>可复现数据（不含原始波形）</summary><pre>'
                 + _esc(json.dumps(_public_payload(report), ensure_ascii=False, indent=2, allow_nan=False))
                 + "</pre></details>")
    parts.append('<footer>经典控制实验室 · 本地生成 · 报告结构版本 '
                 f'{REPORT_SCHEMA} · 本文件不包含设备访问或参数下发功能</footer>')
    parts.append("</main></body></html>")
    return "\n".join(parts)


def write_report(path, report):
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_html(report), encoding="utf-8")
    return target
