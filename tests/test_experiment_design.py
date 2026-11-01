import unittest
import numpy as np

from controllab.core.experiment_design import excitation_plan


class ExperimentDesignTests(unittest.TestCase):
    def test_multistep_has_known_levels_and_sample_clock(self):
        plan = excitation_plan(duration=8, dt=.02, amplitude=2, bias=3, hold=1)
        np.testing.assert_allclose(plan["t"], np.arange(401)*.02)
        self.assertEqual([plan["u"][k*50] for k in range(8)], [3., 5., 3., 1.8, 4.2, 1., 3., 4.6])
        self.assertTrue(np.all((plan["u"] >= 1) & (plan["u"] <= 5)))
        self.assertNotIn("y", plan)
        self.assertIn("设备端执行", plan["note"])

    def test_binary_input_is_reproducible_and_hold_bounded(self):
        one = excitation_plan("prbs", duration=5, dt=.01, amplitude=.6, bias=.1, hold=.2)
        two = excitation_plan("prbs", duration=5, dt=.01, amplitude=.6, bias=.1, hold=.2)
        np.testing.assert_array_equal(one["u"], two["u"])
        self.assertEqual(set(np.round(one["u"], 8)), {-.5, .7})
        blocks = one["u"][:500].reshape(25, 20)
        self.assertTrue(np.all(blocks == blocks[:, :1]))
        self.assertGreater(one["input_changes"], 3)

    def test_sweep_matches_analytical_phase_and_has_no_fake_response(self):
        plan = excitation_plan("chirp", duration=4, dt=.01, amplitude=2, bias=-.3, f_start=.2, f_end=9)
        t = plan["t"]
        expected = -.3+2*np.sin(2*np.pi*(.2*t+(9-.2)*t*t/8))
        np.testing.assert_allclose(plan["u"], expected, atol=1e-14)
        self.assertLessEqual(np.max(abs(plan["u"]+.3)), 2+1e-14)
        self.assertNotIn("signal", plan)

    def test_invalid_or_excessive_parameters_rejected_before_allocation(self):
        cases = ({"kind": "noise"}, {"dt": 0}, {"dt": float("nan")}, {"amplitude": -1},
                 {"bias": 1e9}, {"duration": .1}, {"duration": 3600, "dt": 1e-5},
                 {"hold": .001}, {"duration": 1, "hold": .6},
                 {"kind": "chirp", "f_end": 25}, {"kind": "chirp", "f_start": 5, "f_end": 4},
                 {"kind": "prbs", "seed": True}, {"amplitude": True})
        for options in cases:
            with self.subTest(options=options), self.assertRaises(ValueError):
                excitation_plan(**options)

    def test_sample_count_boundary_and_requested_duration(self):
        plan = excitation_plan("chirp", duration=.29, dt=.01, f_start=.2, f_end=9)
        self.assertEqual(len(plan["t"]), 30)
        plan = excitation_plan("chirp", duration=.295, dt=.01, f_start=.2, f_end=9)
        self.assertLessEqual(plan["t"][-1], .295)


if __name__ == "__main__":
    unittest.main()
