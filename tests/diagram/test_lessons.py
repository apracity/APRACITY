import unittest
import numpy as np
from controllab.diagram.examples import example, LESSONS
from controllab.diagram.engine import Engine


class Lessons(unittest.TestCase):
    def test_cases(self):
        for i in range(len(LESSONS)):
            e=Engine(example(i)).run()
            self.assertEqual(len(e.time),801)
            if i==0:self.assertAlmostEqual(e.data["plant",0][140],1-np.exp(-1))
            if i in (1,2,4):
                self.assertAlmostEqual(e.data["motor",2 if i==2 else 1][-1],1.,delta=.03)
            if i in (5,6):self.assertNotEqual(e.data["y0",0],e.data["y1",0])
