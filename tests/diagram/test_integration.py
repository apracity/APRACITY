import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
import numpy as np
from controllab.diagram.integration import equivalent,plant,import_pid
from controllab.diagram.examples import example
from controllab.diagram.engine import Engine
from controllab.diagram.domain import Diagram
from controllab.core.control_core import Config


class Imports(unittest.TestCase):
    def test_linear(self):
        m=example(0)
        num,den=equivalent(m,("plant",0))
        np.testing.assert_allclose(num,[2])
        np.testing.assert_allclose(den,[1,2])
        with self.assertRaises(ValueError):equivalent(example(1),("motor",1))

    def test_model(self):
        cfg=Config()
        k,p=plant(cfg)
        self.assertEqual(k,"First")
        self.assertEqual(p["tau"],cfg.tau)
        self.assertEqual(import_pid(cfg)["kp"],cfg.kp)

    def test_export(self):
        with TemporaryDirectory() as folder:
            path=Path(folder)/"out.csv"
            Engine(example(0)).run().export(path)
            self.assertEqual(len(path.read_text(encoding="utf-8-sig").splitlines()),802)

    def test_all_files(self):
        paths=list((Path(__file__).resolve().parents[2]/"examples/diagrams").glob("*.cldiagram.json"))
        self.assertEqual(len(paths),7)
        for p in paths:
            self.assertTrue(Engine(Diagram.load(p)).run().data)

    def test_state_and_discrete_tf(self):
        for kind,expected in (("State",.5*(1-np.exp(-2))),("DTF",1-.8**100)):
            m=Diagram(dt=.01,duration=1.)
            m.add("Constant",key="a")
            m.add(kind,key="b")
            m.connect("a","b")
            self.assertAlmostEqual(Engine(m).run().data["b",0][-1],expected)
