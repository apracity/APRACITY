"""Explicit experiment snapshots. No Tk variables, files or device handles."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace
from datetime import datetime, timezone
from uuid import uuid4

from controllab.core.control_core import Config, Trace, metrics

CONDITIONS = ("signal", "target", "dt", "duration", "noise", "measurement_tf",
              "measurement_quantum", "disturbance", "limit")
CONTROLLER = ("controller", "cascade", "kp", "ki", "kd", "tf", "antiwindup",
              "b", "c", "integral_separation", "inner_kp", "inner_ki", "rate_limit",
              "qy", "qv", "effort", "horizon", "smoothness", "observer",
              "observer_q", "observer_r", "observer_pole_factor", "limit")
PLANT = ("model", "gain", "tau", "wn", "zeta", "delay")
UNITS = {"t": "s", "r": "归一化输出", "y": "归一化输出", "u": "归一化输入"}
METRICS = {"rise": "上升/s", "overshoot": "超调/%", "settling": "调节/s",
           "tail_error": "末段误差", "rmse": "RMSE", "iae": "IAE/s",
           "peak_u": "峰值 |u|", "saturation": "饱和/%"}


def model_signature(config: Config) -> tuple:
    shape = {"first": (config.tau,), "second": (config.wn, config.zeta),
             "position": (config.tau,), "double": ()}[config.model]
    return (config.model, config.gain, *shape, config.delay, config.dt)


def incompatibilities(current: Config, saved: Config, units: dict) -> list[str]:
    keys = list(CONDITIONS)
    if current.signal != "step":
        keys.append("frequency")
    if current.disturbance:
        keys.append("disturb_at")
    changes = [key for key in keys if getattr(current, key) != getattr(saved, key)]
    if units != UNITS:
        changes.append("单位")
    return changes


def performance(config: Config, trace: Trace) -> dict:
    result = metrics(trace, config.limit)
    if config.signal != "step" or abs(config.target) < 1e-9:
        for key in ("rise", "overshoot", "settling", "tail_error"):
            result[key] = None
    return result


def apply_part(current: Config, saved: Config, keys: tuple) -> Config:
    return replace(current, **{key: getattr(saved, key) for key in keys}).validate()


@dataclass
class Workspace:
    records: list[dict] = field(default_factory=list)
    selected: list[str] = field(default_factory=list)

    def _add(self, kind: str, name: str, source: str, units: dict, **values) -> dict:
        if not name.strip() or len(name) > 120:
            raise ValueError("名称请填写 1～120 个字符。")
        if len(self.records) >= 64:
            raise ValueError("当前项目已保存 64 项记录，请另存项目后整理历史。")
        entry = dict(id=uuid4().hex, version=1, kind=kind, name=name.strip(),
                     created=datetime.now(timezone.utc).isoformat(), source=source,
                     units=units.copy(), **values)
        self.records.append(entry)
        return entry

    def save_run(self, name: str, config: Config, trace: Trace, context: str = "",
                 offset: float = 0.) -> dict:
        return self._add("run", name, context or "本地仿真", UNITS,
                         config=asdict(config.validate()), trace=asdict(trace), offset=offset)

    def save_dataset(self, name: str, dataset: dict, algorithm: str, params: dict,
                     processed: list) -> dict:
        raw = {k: deepcopy(v) for k, v in dataset.items() if k != "live"}
        units = {"t": "s", **(raw.get("channel_units") or {})}
        return self._add("data", name, raw["name"], units, dataset=raw,
                         algorithm=algorithm, params=params.copy(), processed=list(processed))

    def by_id(self, key: str) -> dict:
        for item in self.records:
            if item["id"] == key:
                return item
        raise ValueError("未找到对应历史记录。")

    def compare(self, current: Config, ids: list[str]) -> None:
        if len(ids) > 3 or len(set(ids)) != len(ids):
            raise ValueError("请选择至多三条不同的仿真记录。")
        for key in ids:
            item = self.by_id(key)
            if item["kind"] != "run":
                raise ValueError("只能叠加仿真结果。")
            changed = incompatibilities(current, Config.from_dict(item["config"]), item["units"])
            if changed:
                raise ValueError(item["name"] + " 工况不同，无法叠加：" + "、".join(changed))
        self.selected = list(ids)

    def resources(self):
        """Stable projections reference a single stored record, never duplicate its arrays."""
        for item in self.records:
            parent = item["id"]
            yield dict(item, type="ExperimentRecords", refs=[])
            if item["kind"] == "data":
                parts = [("Datasets", item["dataset"]), ("AnalysisResults", item["processed"]),
                         ("Settings", {"algorithm": item["algorithm"], "params": item["params"]})]
            else:
                config = Config.from_dict(item["config"])
                parts = [("PlantModels", {k: item["config"][k] for k in PLANT}),
                         ("Controllers", {k: item["config"][k] for k in CONTROLLER}),
                         ("Settings", item["config"]), ("SimulationResults", item["trace"]),
                         ("AnalysisResults", performance(config, Trace(**item["trace"])))]
            for category, data in parts:
                yield dict(id=parent+"/"+category, type=category, refs=[parent], value=data,
                           **{k: item[k] for k in ("name", "created", "source", "version", "units")})
