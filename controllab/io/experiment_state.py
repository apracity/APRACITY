"""完整实验的纯 JSON 保存与读取；数值检查采用标准库，不反序列化运行对象。"""

from __future__ import annotations

import json
import math
import os
import tempfile
from dataclasses import asdict
from pathlib import Path
from datetime import datetime
from uuid import UUID
from controllab.application.workspace import Workspace, UNITS

from controllab.core.control_core import Config
from controllab.core.sample_metadata import validate_sequence, validate_transport_stats


VERSION = 1
MAX_SAMPLES = 150000
MAX_PROJECT_BYTES = 100_000_000
ALGORITHM_PARAMETERS = {
    "raw": (), "moving_average": ("window",), "median": ("window",),
    "lowpass": ("cutoff",), "butterworth": ("cutoff",),
    "notch": ("center", "quality"), "savgol": ("window", "polyorder"),
    "kalman": ("q", "r"), "detrend": ("degree",),
}
PARAMETER_DEFAULTS = {"window": 11, "cutoff": 5., "center": 50., "quality": 20.,
                      "polyorder": 2, "q": .001, "r": .1, "degree": 1}


def _text(value, name, maximum=1000):
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError(f"{name} 应为不超过 {maximum} 个字符的文本。")
    return value


def _number(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} 必须是有限实数，不能包含布尔值、NaN 或无穷大。")
    if abs(value) > 1e100:
        raise ValueError(f"{name} 数量级过大，请先换算数据单位。")
    if not math.isfinite(value):
        raise ValueError(f"{name} 必须是有限实数，不能包含 NaN 或无穷大。")
    return value


def _mapping(value, name, allowed=None):
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError(f"{name} 必须是使用文本键的 JSON 对象。")
    if allowed is not None:
        unknown = set(value)-set(allowed)
        if unknown:
            raise ValueError(f"{name} 含未知字段："+", ".join(sorted(unknown)))
    return value


def _samples(value, name, length=None):
    if not isinstance(value, list) or not 5 <= len(value) <= MAX_SAMPLES:
        raise ValueError(f"{name} 应为含 5～{MAX_SAMPLES} 个点的 JSON 数组。")
    if length is not None and len(value) != length:
        raise ValueError(f"{name} 与时间列长度不同。")
    return [_number(item, f"{name} 第 {index+1} 点") for index, item in enumerate(value)]


def _times(value, name):
    result = _samples(value, name)
    if any(b <= a for a, b in zip(result, result[1:])):
        raise ValueError(f"{name} 必须严格递增，不能重复或倒序。")
    return result


def _dataset(data):
    if data is None:
        return None
    _mapping(data, "dataset", ("t", "signal", "truth", "u", "r", "name", "seq", "transport_stats", "channels", "channel_units", "active_channel", "calibration"))
    if "t" not in data or "signal" not in data:
        raise ValueError("实验数据必须同时包含 t 和 signal。")
    times = _times(data["t"], "数据时间")
    result = {"t": times, "signal": _samples(data["signal"], "信号", len(times)),
              "name": _text(data.get("name", "导入记录"), "数据名称")}
    for key in ("truth", "u", "r"):
        values = data.get(key)
        result[key] = None if values is None else _samples(values, key, len(times))
    if data.get("seq") is not None:
        result["seq"] = validate_sequence(data["seq"], len(times))
    if data.get("transport_stats") is not None:
        result["transport_stats"] = validate_transport_stats(data["transport_stats"])
    from controllab.core.channel_calibration import validate_channel_metadata
    channels = validate_channel_metadata(*(data.get(key) for key in ("channels", "channel_units", "active_channel", "calibration")), len(times))
    if channels["channels"] is not None:
        result.update(channels)
    return result


def _parameters(algorithm, value, dataset=None):
    _mapping(value, f"{algorithm} 参数", ALGORITHM_PARAMETERS[algorithm])
    result = {key: _number(number, f"{algorithm}.{key}") for key, number in value.items()}
    parameters = dict(PARAMETER_DEFAULTS, **result)
    for key in ALGORITHM_PARAMETERS[algorithm]:
        number = parameters[key]
        if key in ("window", "polyorder", "degree") and int(number) != number:
            raise ValueError(f"{key} 必须为整数。")
        if key == "window" and not 1 <= number <= 1001:
            raise ValueError("窗口应为 1～1001 个采样点。")
        if key == "polyorder" and not 0 <= number <= 5:
            raise ValueError("局部多项式阶数应在 0～5 之间。")
        if key == "degree" and not 0 <= number <= 3:
            raise ValueError("趋势多项式阶数应在 0～3 之间。")
        if key in ("cutoff", "center") and number <= 0:
            raise ValueError(f"{key} 必须大于零。")
        if key == "quality" and not .1 <= number <= 1e6:
            raise ValueError("陷波 Q 应在 0.1～1000000 之间。")
        if key == "q" and not 0 <= number <= 1e6:
            raise ValueError("过程方差率 Q 应在 0～1000000 之间。")
        if key == "r" and not 1e-12 <= number <= 1e6:
            raise ValueError("测量方差 R 应在 1e-12～1000000 之间。")
    window = parameters["window"]
    if algorithm in ("median", "savgol") and window % 2 != 1:
        raise ValueError("中值和局部多项式的窗口必须为奇数。")
    if algorithm == "savgol" and (window < 3 or parameters["polyorder"] >= window):
        raise ValueError("局部多项式需要至少 3 点，且阶数必须小于窗口。")
    if dataset is not None:
        n = len(dataset["t"])
        if "window" in ALGORITHM_PARAMETERS[algorithm] and window > n:
            raise ValueError("当前算法窗口大于已保存数据点数。")
        dt = (dataset["t"][-1]-dataset["t"][0])/(n-1)
        if not math.isfinite(dt) or dt <= 0:
            raise ValueError("保存数据的平均采样间隔无效。")
        sample_rate = 1/dt
        if not math.isfinite(sample_rate):
            raise ValueError("保存数据的采样率不是有限数值，请检查时间单位。")
        minimum_frequency = sample_rate*1e-6
        maximum_frequency = sample_rate*(.5-1e-8)
        for key in ("cutoff", "center"):
            if key in ALGORITHM_PARAMETERS[algorithm] and not minimum_frequency <= parameters[key] <= maximum_frequency:
                raise ValueError(f"当前 {key} 应在 {minimum_frequency:g}～{maximum_frequency:g} Hz 之间（与数据算法边界一致）。")
    return result


def _json_metadata(value, name):
    _mapping(value, name)
    count = [0]
    def visit(item, depth=0):
        count[0] += 1
        if count[0] > 20000 or depth > 12:
            raise ValueError(f"{name} 层级或内容过多；这里只保存辨识设置与摘要。")
        if item is None or isinstance(item, bool):
            return item
        if isinstance(item, str):
            return _text(item, name, 10000)
        if isinstance(item, (int, float)):
            return _number(item, name)
        if isinstance(item, list):
            return [visit(child, depth+1) for child in item]
        if isinstance(item, dict):
            _mapping(item, name)
            return {_text(key, name, 200): visit(child, depth+1) for key, child in item.items()}
        raise ValueError(f"{name} 只能包含普通 JSON 数据，不能保存运行对象。")
    return visit(value)


def _baseline(value):
    if value is None:
        return None
    _mapping(value, "baseline", ("trace", "label", "config"))
    if "trace" not in value:
        raise ValueError("对照曲线缺少 trace。")
    trace = _mapping(value["trace"], "baseline.trace", ("t", "r", "y", "u", "measured", "raw_measured", "rate", "label", "controller_info"))
    if not {"t", "r", "y", "u"} <= trace.keys():
        raise ValueError("对照曲线必须包含 t、r、y、u。")
    times = _times(trace["t"], "对照时间")
    result = {"t": times}
    for key in ("r", "y", "u"):
        result[key] = _samples(trace[key], f"对照 {key}", len(times))
    result["measured"] = _samples(trace.get("measured", result["y"]), "对照测量", len(times))
    if trace.get("raw_measured") is not None and trace.get("raw_measured") != []:
        result["raw_measured"] = _samples(trace["raw_measured"], "对照原始测量", len(times))
    result["rate"] = _samples(trace.get("rate", [0]*len(times)), "对照变化率", len(times))
    result["label"] = _text(trace.get("label", "对照曲线"), "对照内部标签")
    result["controller_info"] = _text(trace.get("controller_info", ""), "对照控制器说明", 10000)
    normalized = {"trace": result, "label": _text(value.get("label", "对照曲线"), "对照标签")}
    if "config" in value:
        config = Config.from_dict(value["config"])
        _check_grid(config, result)
        normalized["config"] = asdict(config)
    return normalized


def _check_grid(config, trace):
    count = math.floor(config.duration/config.dt + 1e-9) + 1
    if len(trace["t"]) != count or any(not math.isclose(t, i*config.dt, rel_tol=1e-12)
                                       for i, t in enumerate(trace["t"])):
        raise ValueError("历史结果的时间轴与采样配置不匹配。")
    for t, actual in zip(trace["t"], trace["r"]):
        expected = config.target
        if config.signal == "square" and (t*config.frequency) % 1 >= .5:
            expected *= -1
        elif config.signal == "sine":
            expected *= math.sin(2*math.pi*config.frequency*t)
        if not math.isclose(actual, expected, rel_tol=1e-12, abs_tol=1e-12):
            raise ValueError("历史参考输入与工况不匹配。")


def _workspace(value):
    _mapping(value, "工作空间", ("records", "selected"))
    rows = value.get("records", [])
    if not isinstance(rows, list) or len(rows) > 64:
        raise ValueError("工作空间最多包含 64 项记录。")
    result = Workspace()
    seen = set()
    for item in rows:
        _mapping(item, "历史记录")
        common = {"id", "name", "version", "created", "kind", "source", "units"}
        is_run = item.get("kind") == "run"
        extra = {"config", "trace", "offset"} if is_run else {"dataset", "params", "algorithm", "processed"}
        if set(item) != common | extra or item["kind"] not in ("run", "data"):
            raise ValueError("工作空间类型或字段无效。")
        if type(item["version"]) is not int or item["version"] != 1:
            raise ValueError("工作空间记录版本无效。")
        key = _text(item["id"], "标识", 32)
        if UUID(key).hex != key or key in seen:
            raise ValueError("工作空间记录标识重复或错误。")
        seen.add(key)
        datetime.fromisoformat(_text(item["created"], "创建时间", 64))
        _text(item["name"], "方案名", 120)
        _text(item["source"], "来源", 10000)
        units = _mapping(item["units"], "单位")
        row = {k: item[k] for k in common}
        row["units"] = dict(units)
        if is_run:
            if units != UNITS:
                raise ValueError("仿真单位不兼容。")
            config = Config.from_dict(item["config"])
            trace = _baseline({"trace": item["trace"]})["trace"]
            _check_grid(config, trace)
            row.update(config=asdict(config), trace=trace, offset=_number(item["offset"], "输出偏置"))
        else:
            data = _dataset(item["dataset"])
            algorithm = _text(item["algorithm"], "算法")
            if (not data or algorithm not in ALGORITHM_PARAMETERS or
                    units != {"t": "s", **(data.get("channel_units") or {})}):
                raise ValueError("数据集、单位或算法无效。")
            row.update(dataset=data, algorithm=algorithm,
                       params=_parameters(algorithm, item["params"], data),
                       processed=_samples(item["processed"], "已处理数据", len(data["t"])))
        result.records.append(row)
    selected = value.get("selected", [])
    if not isinstance(selected, list) or not all(isinstance(k, str) for k in selected):
        raise ValueError("对照索引无效。")
    if selected:
        first = result.by_id(selected[0])
        if first["kind"] != "run":
            raise ValueError("数据集不能作为仿真对照。")
        result.compare(Config.from_dict(first["config"]), selected)
    return {"records": result.records, "selected": result.selected}


def validate_project(payload):
    """完整校验后返回独立的普通字典；不改输入，也不修改磁盘。"""
    allowed = ("version", "config", "dataset", "signal_algorithm", "signal_params", "signal_params_cache", "identification", "baseline", "review", "workspace")
    _mapping(payload, "实验文件", allowed)
    if type(payload.get("version")) is not int or payload["version"] != VERSION:
        raise ValueError("完整实验文件需要 version=1；单独参数文件请使用“载入参数”。")
    if "config" not in payload:
        raise ValueError("完整实验文件缺少控制参数 config。")
    try:
        config = asdict(Config.from_dict(payload["config"]))
    except OverflowError as exc:
        raise ValueError("控制参数数量级过大，请检查保存的单位和数值。") from exc
    data = _dataset(payload.get("dataset"))
    algorithm = payload.get("signal_algorithm", "raw")
    if not isinstance(algorithm, str) or algorithm not in ALGORITHM_PARAMETERS:
        raise ValueError("实验文件中的数据处理算法无效。")
    parameters = _parameters(algorithm, payload.get("signal_params", {}), data)
    cached = _mapping(payload.get("signal_params_cache", {}), "signal_params_cache", ALGORITHM_PARAMETERS)
    cache = {key: _parameters(key, value) for key, value in cached.items()}
    identification = payload.get("identification")
    if identification is not None:
        identification = _json_metadata(identification, "辨识设置")
        if "model_context" in identification:
            _text(identification["model_context"], "辨识模型说明", 10000)
    review = _review(payload.get("review"))
    return {"version": VERSION, "config": config, "dataset": data, "signal_algorithm": algorithm,
            "signal_params": parameters, "signal_params_cache": cache,
            "identification": identification,
            "baseline": _baseline(payload.get("baseline")), "review": review,
            **({"workspace": _workspace(payload["workspace"])} if "workspace" in payload else {})}


def _review(value):
    if value is None:
        return None
    _mapping(value, "实测复盘", ("config", "record", "offset", "initial_rate", "confirmed", "goal"))
    config = value.get("config")
    config = None if config is None else asdict(Config.from_dict(config))
    record = _dataset(value.get("record"))
    if record and (record["u"] is None or record["r"] is None):
        raise ValueError("实测复盘记录必须同时包含实际输入 u 和目标 r。")
    confirmed = value.get("confirmed", False)
    if type(confirmed) is not bool:
        raise ValueError("实机参数确认必须为布尔值。")
    if confirmed and config is None:
        raise ValueError("确认实机参数前必须保存对应控制参数。")
    goal = value.get("goal", "balanced")
    if not isinstance(goal, str) or goal not in ("balanced", "low_overshoot", "fast", "smooth"):
        raise ValueError("实测复盘微调目标无效。")
    rate = value.get("initial_rate")
    return {"config": config, "record": record, "offset": _number(value.get("offset", 0), "复盘输出原点"),
            "initial_rate": None if rate is None else _number(rate, "复盘初始变化率"), "confirmed": confirmed, "goal": goal}


def save_project(path, payload, *, replace_existing: bool = True):
    """验证和序列化成功后，使用同目录临时文件原子替换目标文件。"""
    normalized = validate_project(payload)
    encoded = json.dumps(normalized, ensure_ascii=False, indent=2, allow_nan=False).encode("utf-8")
    if len(encoded) > MAX_PROJECT_BYTES:
        raise ValueError("实验文件超过 100 MB，请先截取实验区间。")
    target = Path(path)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", prefix="."+target.name+".", suffix=".tmp", dir=target.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(encoded)
            stream.flush()
            os.fsync(stream.fileno())
        if replace_existing:
            os.replace(temporary, target)
            temporary = None
        elif os.name == "nt":
            # Windows rename refuses an existing destination, including races
            # after the Save As dialog was closed.
            os.rename(temporary, target)
            temporary = None
        else:
            os.link(temporary, target)
    finally:
        if temporary is not None:
            try:
                temporary.unlink()
            except OSError:
                pass


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON 对象包含重复字段："+key)
        result[key] = value
    return result


def _reject_constant(value):
    raise ValueError("实验文件包含非有限数值："+value)


def load_project(path):
    target = Path(path)
    if target.stat().st_size > MAX_PROJECT_BYTES:
        raise ValueError("实验文件超过 100 MB。")
    try:
        raw = target.read_text(encoding="utf-8-sig")
        payload = json.loads(raw, object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    except (json.JSONDecodeError, UnicodeError, RecursionError) as exc:
        raise ValueError("实验文件不是有效的 UTF-8 JSON，请检查文件是否损坏。") from exc
    return validate_project(payload)
