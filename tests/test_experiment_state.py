import copy
import json
import math
import tempfile
import unittest
from dataclasses import asdict
from pathlib import Path
from unittest.mock import patch

from controllab.core.control_core import Config
from controllab.io.experiment_state import load_project, save_project, validate_project


def temporary_directory():
    # 当前沙箱的系统临时目录允许写入但拒绝原子重命名；在已授权工作区测试真实替换。
    base = Path(__file__).resolve().parents[1]/"verification"
    base.mkdir(exist_ok=True)
    return tempfile.TemporaryDirectory(dir=base)


def sample_project():
    t = [0, .01, .02, .03, .04]
    y = [0, .5, 1, .5, 0]
    return {"version": 1, "config": asdict(Config(controller="lqr", model="position")),
            "dataset": {"t": t, "signal": y, "truth": [0, .4, .9, .4, 0],
                        "u": [0, 1, 1, 0, 0], "r": [1]*5, "name": "实验甲"},
            "signal_algorithm": "lowpass", "signal_params": {"cutoff": 5},
            "signal_params_cache": {"median": {"window": 11}, "kalman": {"q": .01, "r": .1}},
            "identification": {"method": "arx", "max_delay": 10, "validation_used_for_selection": True},
            "baseline": {"trace": {"t": t, "r": [1]*5, "y": y, "u": [1]*5}, "label": "修改前"}}


class ExperimentStateTests(unittest.TestCase):
    def test_minimal_project_normalizes_safe_defaults(self):
        project = validate_project({"version": 1, "config": {}})
        self.assertIsNone(project["dataset"])
        self.assertIsNone(project["identification"])
        self.assertIsNone(project["baseline"])
        self.assertEqual(project["config"], asdict(Config()))
        self.assertEqual(project["signal_algorithm"], "raw")
        self.assertEqual(project["signal_params_cache"], {})

    def test_full_project_roundtrip_preserves_data_controls_and_cached_parameters(self):
        payload = sample_project()
        original = copy.deepcopy(payload)
        with temporary_directory() as folder:
            path = Path(folder)/"完整实验.json"
            save_project(path, payload)
            loaded = load_project(path)
            self.assertEqual(loaded, validate_project(payload))
            self.assertEqual(loaded["config"]["controller"], "lqr")
            self.assertEqual(loaded["dataset"]["name"], "实验甲")
            self.assertEqual(loaded["dataset"]["u"], [0, 1, 1, 0, 0])
            self.assertEqual(loaded["signal_params_cache"]["median"]["window"], 11)
            self.assertEqual(loaded["baseline"]["trace"]["measured"], payload["dataset"]["signal"])
            self.assertEqual(loaded["baseline"]["trace"]["rate"], [0]*5)
        self.assertEqual(payload, original)

    def test_missing_optional_columns_do_not_invent_true_values(self):
        payload = sample_project()
        for key in ("truth", "u", "r"):
            del payload["dataset"][key]
        normalized = validate_project(payload)
        self.assertIsNone(normalized["dataset"]["truth"])
        self.assertIsNone(normalized["dataset"]["u"])
        self.assertIsNone(normalized["dataset"]["r"])

    def test_corrupt_nonfinite_duplicate_and_non_utf8_json_are_rejected(self):
        bad = [b'{broken', b'{"version":1,"config":{"gain":NaN}}',
               b'{"version":1,"config":{"gain":1e999}}',
               b'{"version":1,"version":1,"config":{}}', b'\xff\xfe\x00\x00']
        with temporary_directory() as folder:
            path = Path(folder)/"坏记录.json"
            for raw in bad:
                with self.subTest(raw=raw):
                    path.write_bytes(raw)
                    with self.assertRaises(ValueError):
                        load_project(path)

    def test_unknown_version_fields_or_invalid_control_config_are_rejected(self):
        cases = [{"config": {}}, {"version": True, "config": {}}, {"version": 2, "config": {}},
                 {"version": 1}, {"version": 1, "config": {}, "typo": 1},
                 {"version": 1, "config": {"dt": 0}},
                 {"version": 1, "config": {"gain": 10**400}},
                 {"version": 1, "config": {"controller": "invented"}}]
        for payload in cases:
            with self.subTest(payload=payload), self.assertRaises(ValueError):
                validate_project(payload)

    def test_invalid_dataset_lengths_numbers_and_times_are_rejected(self):
        changes = [("signal", [1]*4), ("t", [0, 1, 1, 3, 4]), ("t", [0, 1, 0, 3, 4]),
                   ("signal", [0, 1, True, 3, 4]), ("u", [0, 1, float("nan"), 3, 4]),
                   ("truth", [1]*6), ("r", [1, 2, float("inf"), 3, 4]),
                   ("signal", [0, "1", 2, 3, 4]), ("signal", (0, 1, 2, 3, 4))]
        changes.append(("signal", [0, 1, 10**400, 3, 4]))
        for key, value in changes:
            payload = sample_project()
            payload["dataset"][key] = value
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                validate_project(payload)

    def test_active_filter_parameters_obey_saved_data_not_just_global_ranges(self):
        cases = [("lowpass", {"cutoff": 50}), ("median", {"window": 4}),
                 ("median", {"window": 11}), ("savgol", {"window": 3, "polyorder": 3}),
                 ("kalman", {"r": 0}), ("raw", {"cutoff": 5}), ("notch", {"center": 5, "quality": 0})]
        for algorithm, params in cases:
            payload = sample_project()
            payload["signal_algorithm"], payload["signal_params"] = algorithm, params
            with self.subTest(algorithm=algorithm, params=params), self.assertRaises(ValueError):
                validate_project(payload)

    def test_invalid_inactive_cache_and_runtime_objects_are_rejected(self):
        cases = [lambda p: p.update(signal_params_cache={"unknown": {}}),
                 lambda p: p.update(signal_params_cache={"median": {"window": 4}}),
                 lambda p: p.update(identification={"runtime": object()}),
                 lambda p: p.update(identification={"coefficient": float("nan")}),
                 lambda p: p.update(identification={"numbers": {1: "value"}})]
        for change in cases:
            payload = sample_project()
            change(payload)
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_project(payload)

    def test_active_frequency_boundaries_match_backend_and_remain_exact(self):
        from controllab.core.data_analysis import process_signal
        fs = 100.0
        lower, upper = fs*1e-6, fs*(.5-1e-8)
        for algorithm, key in (("lowpass", "cutoff"), ("butterworth", "cutoff"), ("notch", "center")):
            for boundary in (lower, upper):
                payload = sample_project()
                payload["signal_algorithm"], payload["signal_params"] = algorithm, {key: boundary}
                with self.subTest(algorithm=algorithm, boundary=boundary):
                    normalized = validate_project(payload)
                    self.assertEqual(normalized["signal_params"][key], boundary)
                    data = normalized["dataset"]
                    result = process_signal(data["t"], data["signal"], algorithm, normalized["signal_params"])
                    self.assertEqual(len(result.processed), len(data["t"]))

    def test_active_frequency_just_outside_either_backend_boundary_is_rejected(self):
        fs = 100.0
        outside = (math.nextafter(fs*1e-6, 0), math.nextafter(fs*(.5-1e-8), math.inf))
        for algorithm, key in (("lowpass", "cutoff"), ("butterworth", "cutoff"), ("notch", "center")):
            for frequency in outside:
                payload = sample_project()
                payload["signal_algorithm"], payload["signal_params"] = algorithm, {key: frequency}
                with self.subTest(algorithm=algorithm, frequency=frequency), self.assertRaises(ValueError):
                    validate_project(payload)

    def test_inactive_cached_frequency_can_belong_to_another_sample_rate(self):
        payload = sample_project()
        payload["signal_algorithm"], payload["signal_params"] = "raw", {}
        payload["signal_params_cache"] = {"lowpass": {"cutoff": 2000}, "notch": {"center": 800, "quality": 20}}
        result = validate_project(payload)
        self.assertEqual(result["signal_params_cache"]["lowpass"]["cutoff"], 2000)
        self.assertEqual(result["signal_params_cache"]["notch"]["center"], 800)

    def test_bad_baseline_is_not_partially_accepted(self):
        for trace in ({"t": [0]*5, "r": [1]*5, "y": [1]*5, "u": [1]*5},
                      {"t": [0, 1, 2, 3, 4], "r": [1]*4, "y": [1]*5, "u": [1]*5}):
            payload = sample_project()
            payload["baseline"]["trace"] = trace
            with self.subTest(trace=trace), self.assertRaises(ValueError):
                validate_project(payload)

    def test_model_context_must_be_text_before_ui_can_use_it(self):
        for value in ([], {}, 1, True, None, "x"*10001):
            payload = sample_project()
            payload["identification"] = {"model_context": value}
            with self.subTest(value_type=type(value).__name__), self.assertRaises(ValueError):
                validate_project(payload)
        payload["identification"] = {"model_context": "增量模型：Δy=y−0.35"}
        self.assertEqual(validate_project(payload)["identification"]["model_context"], "增量模型：Δy=y−0.35")

    def test_invalid_save_keeps_old_file_and_creates_no_temporary_file(self):
        with temporary_directory() as folder:
            path = Path(folder)/"实验.json"
            save_project(path, sample_project())
            old_bytes = path.read_bytes()
            payload = sample_project()
            payload["dataset"]["signal"][2] = float("nan")
            with self.assertRaises(ValueError):
                save_project(path, payload)
            self.assertEqual(path.read_bytes(), old_bytes)
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_replace_failure_keeps_old_file_and_cleans_temporary_file(self):
        with temporary_directory() as folder:
            path = Path(folder)/"实验.json"
            path.write_text("old content", encoding="utf-8")
            with patch('controllab.io.experiment_state.os.replace', side_effect=PermissionError("locked")), self.assertRaises(PermissionError):
                save_project(path, sample_project())
            self.assertEqual(path.read_text(encoding="utf-8"), "old content")
            self.assertEqual(list(Path(folder).iterdir()), [path])

    def test_load_does_not_mutate_disk_or_return_shared_lists(self):
        payload = sample_project()
        validated = validate_project(payload)
        validated["dataset"]["signal"][0] = 999
        validated["config"]["kp"] = 999
        self.assertNotEqual(payload["dataset"]["signal"][0], 999)
        self.assertNotEqual(payload["config"]["kp"], 999)

    def test_missing_path_is_an_io_error(self):
        with temporary_directory() as folder:
            with self.assertRaises(FileNotFoundError):
                load_project(Path(folder)/"missing.json")

    def test_utf8_bom_is_accepted(self):
        with temporary_directory() as folder:
            path = Path(folder)/"bom.json"
            path.write_text(json.dumps({"version": 1, "config": {}}), encoding="utf-8-sig")
            self.assertEqual(load_project(path)["version"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
