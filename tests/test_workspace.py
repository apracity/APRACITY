import copy
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory

from controllab.application.workspace import Workspace, CONTROLLER, apply_part, model_signature
from controllab.core.control_core import Config, simulate
from controllab.io.experiment_state import load_project, save_project, validate_project


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        self.w = Workspace()
        self.c = Config(duration=.2)
        self.trace = simulate(self.c)
        self.item = self.w.save_run("方案", self.c, self.trace)
        self.keys = [self.item["id"]]
        self.w.compare(self.c, self.keys)
        self.payload = {"version": 1, "config": asdict(self.c), "workspace": asdict(self.w)}

    def test_roundtrip_and_independent_records(self):
        dataset = dict(name="试验", t=list(range(10)), signal=list(range(10)))
        self.w.save_dataset("采样", dataset, "raw", {}, dataset["signal"])
        dataset["signal"][0] = 99
        self.c.kp = 99
        self.trace.y[0] = 99
        with TemporaryDirectory() as tmp:
            path = Path(tmp)/"test.clab.json"
            save_project(path, dict(self.payload, workspace=asdict(self.w)))
            w = Workspace(**load_project(path)["workspace"])
        self.assertEqual(w.selected, self.keys)
        self.assertEqual(w.records[1]["dataset"]["signal"][0], 0)
        self.assertEqual(w.records[0]["trace"]["y"][0], 0)
        self.assertNotEqual(w.records[0]["config"]["kp"], 99)
        resources = list(w.resources())
        self.assertEqual(len({r["id"] for r in resources}), len(resources))
        self.assertEqual(len({r["type"] for r in resources}), 7)

    def test_invalid_references_units_and_sampling_are_rejected(self):
        for mutation in (lambda w: w["selected"].append("missing"),
                         lambda w: w["records"].append(self.item),
                         lambda w: w["records"][0]["trace"]["t"].pop(),
                         lambda w: w["records"][0]["trace"]["r"].__setitem__(1, 2),
                         lambda w: w["records"][0]["units"].update(t="ms")):
            payload = copy.deepcopy(self.payload)
            mutation(payload["workspace"])
            with self.assertRaises(ValueError):
                validate_project(payload)

    def test_exclusive_project_save_preserves_existing_file(self):
        with TemporaryDirectory() as folder:
            path = Path(folder)/"first.clab.json"
            save_project(path, self.payload, replace_existing=False)
            original = path.read_bytes()
            with self.assertRaises(FileExistsError):
                save_project(path, {"version": 1, "config": {}}, replace_existing=False)
            self.assertEqual(path.read_bytes(), original)
            self.assertEqual(list(path.parent.iterdir()), [path])

    def test_fair_conditions_and_controller_reuse(self):
        model = replace(self.c, model="second", kp=9)
        self.w.compare(model, self.keys)
        self.assertNotEqual(model_signature(model), model_signature(self.c))
        self.assertEqual(apply_part(model, self.c, CONTROLLER), replace(model, kp=self.c.kp))
        with self.assertRaises(ValueError):
            apply_part(model, Config(model="position", cascade=True), CONTROLLER)
        for changes in (dict(target=-1), dict(dt=.005), dict(duration=1),
                        dict(limit=1), dict(disturbance=1), dict(signal="sine")):
            with self.assertRaises(ValueError):
                self.w.compare(replace(self.c, **changes), self.keys)
