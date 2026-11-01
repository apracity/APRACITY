"""Independent sample-recursion and augmented-state checks; no serial hardware."""
from dataclasses import asdict, replace
import json
import math
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

import numpy as np

from controllab.core.control_core import Config, MeasurementChain, export_c, simulate
from controllab.core.frequency_analysis import (
    _closed_realization, analyze_frequency, sampled_loop_response,
    sampled_measurement_response,
)
from controllab.core.advanced_control import LQRController
from controllab.core.observer import StateObserver
from controllab.core.response_review import _replay


class MeasurementChainTests(unittest.TestCase):
    def test_defaults_and_old_parameters_are_exact_pass_through(self):
        old = asdict(Config())
        del old["measurement_tf"], old["measurement_quantum"]
        a = Config.from_dict(old)
        self.assertEqual((a.measurement_tf, a.measurement_quantum), (0., 0.))
        samples = [.0, -.15, .26, 1., -1.]
        chain = MeasurementChain(a)
        self.assertEqual([chain.update(value) for value in samples], samples)
        original = simulate(a)
        explicit = simulate(replace(a, measurement_tf=0, measurement_quantum=0))
        for name in ("t", "r", "y", "u", "measured", "rate", "controller_info"):
            self.assertEqual(getattr(original, name), getattr(explicit, name))
        self.assertEqual(original.raw_measured, original.measured)

    def test_quantize_then_filter_matches_scalar_recursion_and_half_ties(self):
        c = Config(measurement_tf=.04, measurement_quantum=.1, dt=.01)
        chain = MeasurementChain(c)
        state = 0.
        for value in (.05, -.05, .25, -.25, 0., .14, .16):
            q = math.copysign(math.floor(abs(value/.1)+.5), value)*.1
            state = .8*state+.2*q
            self.assertAlmostEqual(chain.update(value), state, places=15)

    def test_trace_measurement_is_entire_sensor_path_not_derivative_only(self):
        c = Config(kd=0, noise=.2, measurement_tf=.08, measurement_quantum=.02)
        trace = simulate(c)
        state = 0.
        alpha = .08/(.08+c.dt)
        for raw, actual in zip(trace.raw_measured, trace.measured):
            quantized = .02*math.copysign(math.floor(abs(raw/.02)+.5), raw)
            state = alpha*state+(1-alpha)*quantized
            self.assertAlmostEqual(actual, state, places=13)
        self.assertGreater(np.max(np.abs(np.asarray(trace.raw_measured)-trace.measured)), .1)
        self.assertIn("完整测量链", trace.controller_info)

    def test_filter_reduces_stationary_white_noise_in_zero_control_experiment(self):
        c = Config(kp=0, ki=0, kd=0, noise=.1, measurement_tf=.1, duration=10)
        trace = simulate(c)
        self.assertLess(np.std(trace.measured[100:]), .35*np.std(trace.raw_measured[100:]))
        np.testing.assert_array_equal(trace.y, 0.)

    def test_configuration_bounds_and_nonfinite_values_are_rejected(self):
        for name, values in (("measurement_tf", (-1., 10.1, float("nan"), True)),
                             ("measurement_quantum", (-.1, 10001., float("inf"), False))):
            for value in values:
                with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                    replace(Config(), **{name: value}).validate()
        Config(measurement_tf=10, measurement_quantum=10000).validate()

    def test_filter_response_is_exact_discrete_recursion_with_dc_and_nyquist(self):
        c = Config(measurement_tf=.04)
        frequencies = np.array([0., .5, 5., 50.])
        alpha = .8
        expected = (1-alpha)/(1-alpha*np.exp(-2j*np.pi*frequencies*c.dt))
        np.testing.assert_allclose(sampled_measurement_response(c, frequencies), expected, atol=2e-15)
        self.assertEqual(sampled_measurement_response(Config(), frequencies).tolist(), [1+0j]*4)
        with self.assertRaises(ValueError):
            sampled_measurement_response(c, [50.1])

    def test_pid_loop_uses_filter_only_in_feedback_not_reference_numerator(self):
        base = Config(kp=1.2, ki=3, b=.4)
        filtered = replace(base, measurement_tf=.04)
        f = np.array([.1, 1., 5., 20.])
        loop, _, tracked, _ = sampled_loop_response(base, f)
        changed, sensitivity, result, _ = sampled_loop_response(filtered, f)
        h = sampled_measurement_response(filtered, f)
        np.testing.assert_allclose(changed, loop*h, atol=2e-13)
        np.testing.assert_allclose(sensitivity, 1/(1+loop*h), atol=2e-13)
        np.testing.assert_allclose(result, tracked*(1+loop)/(1+loop*h), atol=2e-13)

    def test_augmented_realization_reproduces_filtered_pid_and_all_lqr_topologies(self):
        cases = [Config(kd=.15, b=.6, c=.2),
                 Config(model="second", kd=.3),
                 Config(model="position", cascade=True, kp=2, ki=.1),
                 Config(controller="lqr", model="first"),
                 Config(controller="lqr", model="position"),
                 Config(controller="lqr", model="second", observer="luenberger")]
        for base in cases:
            for delay in (0., .025):
                with self.subTest(model=base.model, controller=base.controller, observer=base.observer, delay=delay):
                    c = replace(base, delay=delay, measurement_tf=.035, duration=1.,
                                dt=.01, limit=10000, rate_limit=10000, target=.01)
                    if c.controller == "pid":
                        matrix, forcing = _closed_realization(c)
                    else:
                        lqr = LQRController(c)
                        observer = StateObserver(c, kind="luenberger") if c.observer == "luenberger" else None
                        matrix, forcing = _closed_realization(c, lqr.k, observer)
                    state = np.zeros(len(matrix))
                    output = []
                    for _ in range(101):
                        output.append(state[0])
                        state = matrix@state+forcing*c.target
                    np.testing.assert_allclose(simulate(c).y, output, rtol=2e-10, atol=2e-12)

    def test_replay_uses_identical_filter_and_quantizer_states(self):
        for c in (Config(measurement_tf=.04, measurement_quantum=.05),
                  Config(controller="lqr", model="position", observer="luenberger", measurement_tf=.03)):
            actual = simulate(c)
            replay = _replay(actual.t, actual.r, 0., 0., c, 0., None)
            for name in ("y", "u", "measured", "raw_measured"):
                np.testing.assert_allclose(getattr(actual, name), getattr(replay, name), atol=2e-12)

    def test_frequency_analysis_adds_real_filter_state_and_quantizer_caveat(self):
        base = analyze_frequency(Config())
        changed = analyze_frequency(Config(measurement_tf=.04, measurement_quantum=.01))
        self.assertEqual(changed.stats["internal_state_count"], base.stats["internal_state_count"]+1)
        self.assertNotAlmostEqual(changed.stats["phase_margin_deg"], base.stats["phase_margin_deg"], places=4)
        self.assertIn("H(z)", changed.explanation)
        self.assertTrue(any("量化为非线性" in warning for warning in changed.warnings))
        mpc = analyze_frequency(Config(controller="mpc", duration=1, measurement_tf=.04))
        self.assertEqual(mpc.stats["pole_status"], "terminal_reference_only")
        self.assertTrue(any("不包含已启用的测量低通" in warning for warning in mpc.warnings))

    def test_generated_c_measurement_chain_matches_streaming_python(self):
        compiler = Path("D:/tools/JetBrains/CLion 2025.3.2/bin/mingw/bin/gcc.exe")
        if not compiler.exists():
            located = shutil.which("gcc")
            if not located:
                self.skipTest("gcc unavailable")
            compiler = Path(located)
        c = Config(kp=.8, ki=.3, measurement_tf=.04, measurement_quantum=.1)
        header, source = export_c(c)
        harness = '#include "control_pid.h"\n#include <stdio.h>\nint main(void){ControlState s;Control_Reset(&s);float y;while(scanf("%f",&y)==1) printf("%.9g\\n",Control_Update(&s,1.f,y,0.f));return 0;}\n'
        values = [.05, -.05, .25, -.25, .14, .16]+[math.sin(i*.1) for i in range(100)]
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder/"control_pid.h").write_text(header, encoding="utf-8")
            (folder/"control_pid.c").write_text(source, encoding="utf-8")
            (folder/"probe.c").write_text(harness, encoding="ascii")
            exe = folder/"probe.exe"
            completed = subprocess.run([str(compiler), "-B", str(compiler.parent)+"/", "-std=c99", "-Wall", "-Wextra", "-Werror",
                                        str(folder/"control_pid.c"), str(folder/"probe.c"), "-o", str(exe)], capture_output=True, text=True, timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stderr)
            measured = subprocess.run([str(exe)], input="\n".join(map(str, values)), capture_output=True, text=True, timeout=10)
            self.assertEqual(measured.returncode, 0, measured.stderr)
            output = np.array(list(map(float, measured.stdout.split())))
        from controllab.core.control_core import PID
        pid, chain = PID(c.kp, c.ki, c.kd, c.dt, c.tf, c.limit), MeasurementChain(c)
        expected = [pid.step(1., chain.update(value)) for value in values]
        np.testing.assert_allclose(output, expected, atol=2e-6, rtol=2e-6)


if __name__ == "__main__":
    unittest.main()
