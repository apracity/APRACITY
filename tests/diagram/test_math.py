import unittest
import math
import numpy as np
from scipy import signal
from controllab.diagram.domain import Diagram
from controllab.diagram.engine import Engine


def chain(kind, dt=.01, **params):
    m=Diagram(dt=dt,duration=1.)
    m.add("Constant",key="u")
    m.add(kind,key="a",**params)
    m.connect("u","a")
    return m


class Math(unittest.TestCase):
    def test_first(self):
        e=Engine(chain("First")).run()
        np.testing.assert_allclose(e.data["a",0],1-np.exp(-2*np.array(e.time)),atol=1e-8)

    def test_second(self):
        e=Engine(chain("Second")).run()
        t,y=signal.step(([25],[1,4,25]),T=np.array(e.time))
        np.testing.assert_allclose(e.data["a",0],y,atol=2e-7)

    def test_convergence(self):
        errors=[abs(Engine(chain("First",h)).run().data["a",0][-1]-1+math.exp(-2)) for h in (.1,.05)]
        self.assertGreater(errors[0]/errors[1],15)

    def test_initial_integral(self):
        m=chain("Integrator",x0=3.)
        m.solver="Euler"
        self.assertAlmostEqual(Engine(m).run().data["a",0][-1],4.)

    def test_feedback(self):
        m=chain("Sum")
        m.add("P",key="p")
        m.add("Integrator",key="x")
        m.connect("a","p")
        m.connect("p","x")
        m.connect("x","a",1)
        y=Engine(m).run().data
        self.assertAlmostEqual(y["x",0][-1],1-math.exp(-2))
        m.blocks=dict(reversed(list(m.blocks.items())))
        self.assertEqual(y,Engine(m).run().data)

    def test_loop(self):
        m=chain("Sum")
        m.add("Gain",key="g")
        m.connect("a","g")
        m.connect("g","a",1)
        with self.assertRaisesRegex(ValueError,"代数环"): Engine(m)

    def test_parallel(self):
        m=chain("Gain",gain=3.)
        m.add("Sum",key="s")
        m.connect("a","s")
        m.connect("u","s",1)
        self.assertEqual(Engine(m).run().data["s",0][0],2.)

    def test_discrete(self):
        m=chain("Unit")
        m.add("Unit",key="b")
        m.connect("a","b")
        self.assertEqual(Engine(m).run().data["b",0][:3],[0,0,1])

    def test_seed(self):
        m=Diagram()
        m.add("Noise",key="n")
        self.assertEqual(Engine(m).run().data,Engine(m).run().data)

    def test_invalid(self):
        with self.assertRaises(ValueError): chain("TF",den=[0])
        with self.assertRaises(ValueError): Engine(chain("Hold",period=.015))
        with self.assertRaises(ValueError): Engine(chain("Sum"))

    def test_transfer(self):
        e=Engine(chain("TF")).run()
        self.assertAlmostEqual(e.data["a",0][-1],2*(1-math.exp(-2)))
