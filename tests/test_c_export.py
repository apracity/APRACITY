"""Compile generated PID C in a child process; never load a DLL with ctypes."""
import json
import math
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
from dataclasses import asdict

from controllab.core.control_core import Config, PID, export_c


PARITY_SUMMARY = {}
HARNESS = r'''#include "control_pid.h"
#include <math.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef struct { uint64_t before; ControlState state; uint64_t after; } Guard;
static float value(const char *text) {
    if (!strcmp(text,"nan")) return NAN;
    if (!strcmp(text,"inf")) return INFINITY;
    if (!strcmp(text,"-inf")) return -INFINITY;
    return (float)strtod(text,NULL);
}
int main(int argc, char **argv) {
    Guard g; char r[96],y[96],v[96]; float output;
    g.before=UINT64_C(0x123456789abcdef0); g.after=UINT64_C(0xfedcba9876543210);
    Control_Reset(&g.state);
    if (argc==9) {
        g.state.outer.integral=value(argv[1]); g.state.outer.derivative=value(argv[2]);
        g.state.outer.previous=value(argv[3]); g.state.outer.ready=atoi(argv[4]);
        g.state.inner.integral=value(argv[5]); g.state.inner.derivative=value(argv[6]);
        g.state.inner.previous=value(argv[7]); g.state.inner.ready=atoi(argv[8]);
    }
    printf("ABI %zu %zu %zu %zu\n",sizeof(PidState),sizeof(ControlState),
           offsetof(PidState,ready),offsetof(ControlState,inner));
    while (scanf("%95s %95s %95s",r,y,v)==3) {
        output=Control_Update(&g.state,value(r),value(y),value(v));
        printf("%.9g %.9g %.9g %.9g %d %.9g %.9g %.9g %d %d\n",output,
               g.state.outer.integral,g.state.outer.derivative,g.state.outer.previous,g.state.outer.ready,
               g.state.inner.integral,g.state.inner.derivative,g.state.inner.previous,g.state.inner.ready,
               g.before==UINT64_C(0x123456789abcdef0) && g.after==UINT64_C(0xfedcba9876543210));
    }
    return 0;
}
'''


def float32(value):
    return struct.unpack('f', struct.pack('f', value))[0]


class GeneratedCControllerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        known = Path('D:/tools/JetBrains/CLion 2025.3.2/bin/mingw/bin/gcc.exe')
        compiler = str(known) if known.exists() else shutil.which('gcc')
        if compiler is None:
            raise unittest.SkipTest('gcc unavailable: generated C was not compiled')
        cls.compiler = Path(compiler)
        cls.env = dict(os.environ)
        cls.env['PATH'] = str(cls.compiler.parent)+os.pathsep+cls.env.get('PATH', '')
        cls.temporary = tempfile.TemporaryDirectory(prefix='clab-c-export-')
        cls.folder = Path(cls.temporary.name)
        cls.cache = {}

    @classmethod
    def tearDownClass(cls):
        cls.temporary.cleanup()

    def run_c(self, config, rows, initial=None):
        key = json.dumps(asdict(config), sort_keys=True)
        if key not in self.cache:
            folder = self.folder/str(len(self.cache))
            folder.mkdir()
            header, source = export_c(config)
            (folder/'control_pid.h').write_text(header, encoding='utf-8')
            (folder/'control_pid.c').write_text(source, encoding='utf-8')
            (folder/'main.c').write_text(HARNESS, encoding='ascii')
            executable = folder/'probe.exe'
            result = subprocess.run([str(self.compiler), '-B', str(self.compiler.parent)+'/',
                                     '-std=c99', '-Wall', '-Wextra', '-Werror',
                                     str(folder/'control_pid.c'), str(folder/'main.c'), '-o', str(executable)],
                                    env=self.env, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.cache[key] = executable
        arguments = [str(self.cache[key])]
        if initial is not None:
            arguments += [str(value) for value in initial]
        text = ''.join(' '.join(format(float32(value), '.17g') for value in row)+'\n' for row in rows)
        completed = subprocess.run(arguments, input=text, text=True, capture_output=True,
                                   env=self.env, timeout=10)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        lines = completed.stdout.splitlines()
        self.assertEqual(list(map(int, lines[0].split()[1:])), [16, 32, 12, 16])
        values = [list(map(float, line.split())) for line in lines[1:]]
        self.assertEqual(len(values), len(rows))
        for value in values:
            self.assertEqual(value[-1], 1, 'control state wrote outside the C-owned struct')
            self.assertTrue(all(math.isfinite(x) for x in value), value)
        return values

    def assert_reset(self, result):
        self.assertEqual(result[:9], [0.]*9)

    def test_compiled_c_matches_nondefault_weights_separation_cascade_and_initialization(self):
        cases = {
            'legacy': Config(),
            'weighted_separation_aw': Config(kd=.2, b=.4, c=.6, integral_separation=.5),
            'weighted_no_aw_tf0': Config(kd=.02, tf=0, b=.4, c=.6, integral_separation=.5, antiwindup=False),
            'cascade_weighted_separation': Config(model='position', cascade=True, kp=3, ki=.5, kd=.1,
                                                  b=.4, c=.3, integral_separation=.5,
                                                  inner_kp=2, inner_ki=8, rate_limit=2),
            'measurement_derivative_start': Config(kp=0, ki=0, kd=1, c=0, limit=1000),
            'setpoint_derivative_start': Config(kp=0, ki=0, kd=1, c=1, limit=1000),
        }
        rows = [(1, .3, .1), (1, .3, .1), (.5, 0, 0), (-.5, 0, 0), (.5001, 0, 0), (.4999, 0, 0), (.1, 0, 0)]
        rows += [(1.5*math.sin(k*.07), .4*math.cos(k*.031), .2*math.sin(k*.047)) for k in range(2000)]
        for name, c in cases.items():
            with self.subTest(case=name):
                values = self.run_c(c, rows)
                outer = PID(c.kp, c.ki, c.kd, c.dt, c.tf, c.rate_limit if c.cascade else c.limit,
                            c.antiwindup, c.b, c.c, c.integral_separation)
                inner = PID(c.inner_kp, c.inner_ki, 0, c.dt, c.tf, c.limit, c.antiwindup)
                errors, tolerances = [], []
                for source, actual in zip(rows, values):
                    r, y, v = map(float32, source)
                    expected = outer.step(r, y)
                    if c.cascade:
                        expected = inner.step(expected, v)
                    errors.append(abs(actual[0]-expected))
                    # Differentiation can cancel near-zero outputs after
                    # float32 rounding; retain a small absolute error floor.
                    tolerances.append(5e-6+3e-6*abs(expected))
                    # Different previous-source sign for c>0 is intentional;
                    # derivative/integral and the exported output must agree.
                    self.assertAlmostEqual(actual[1], outer.integral, delta=2e-5*max(1, abs(outer.integral)))
                    self.assertAlmostEqual(actual[2], outer.derivative, delta=2e-5*max(1, abs(outer.derivative)))
                normalized = max(error/tolerance for error, tolerance in zip(errors, tolerances))
                self.assertLess(normalized, 1)
                PARITY_SUMMARY[name] = dict(samples=len(rows), max_abs_difference=max(errors),
                                           tolerance='5e-6 + 3e-6*abs(Python output)',
                                           max_tolerance_fraction=normalized)
        self.assertEqual(self.run_c(cases['measurement_derivative_start'], rows[:1])[0][0], 0)
        self.assertGreater(self.run_c(cases['setpoint_derivative_start'], rows[:1])[0][0], 20)

    def test_finite_derivative_overflow_resets_and_normal_input_recovers(self):
        c = Config(kp=0, ki=0, kd=1, tf=0)
        values = self.run_c(c, [(0, 0, 0), (0, 3e38, 0), (0, 0, 0), (0, .01, 0)])
        self.assert_reset(values[1])
        self.assertEqual(values[2][0], 0)
        self.assertAlmostEqual(values[3][0], -1, places=5)

    def test_finite_error_and_proportional_overflow_fail_closed(self):
        for c, bad in ((Config(), (3e38, -3e38, 0)),
                       (Config(kp=10000, ki=0, kd=0, tf=0), (1e36, 0, 0))):
            with self.subTest(bad=bad):
                values = self.run_c(c, [bad, (.0001, 0, 0)])
                self.assert_reset(values[0])
                fresh = self.run_c(c, [(.0001, 0, 0)])
                self.assertEqual(values[1], fresh[0])

    def test_integral_delta_and_candidate_overflow_reset_both_loops(self):
        c = Config(kp=0, ki=10000, kd=0, dt=.1, tf=0)
        initial = [3e38, 0, 0, 0, .7, .8, .9, 1]
        values = self.run_c(c, [(1e35, 0, 0), (.0001, 0, 0)], initial)
        self.assert_reset(values[0])
        self.assertAlmostEqual(values[1][0], .1, places=6)
        self.assert_reset(self.run_c(c, [(1e37, 0, 0)])[0])

    def test_nonfinite_inputs_and_corrupt_states_reset_and_recover(self):
        c = Config(kp=1, ki=1, kd=.1)
        fresh = self.run_c(c, [(.2, .1, 0)])[0]
        for field in range(3):
            for bad in (math.nan, math.inf, -math.inf):
                row = [.2, .1, 0]
                row[field] = bad
                with self.subTest(input=field, value=bad):
                    values = self.run_c(c, [row, (.2, .1, 0)], [1, 2, 3, 1, 4, 5, 6, 1])
                    self.assert_reset(values[0])
                    self.assertEqual(values[1], fresh)
        for field in (0, 1, 2, 4, 5, 6):
            initial = [1, 2, 3, 1, 4, 5, 6, 1]
            initial[field] = math.nan
            with self.subTest(state=field):
                values = self.run_c(c, [(.2, .1, 0), (.2, .1, 0)], initial)
                self.assert_reset(values[0])
                self.assertEqual(values[1], fresh)

    def test_inner_loop_overflow_also_resets_already_updated_outer(self):
        c = Config(model='position', cascade=True, kp=1, ki=1, kd=0,
                   inner_kp=10000, inner_ki=0, tf=0)
        values = self.run_c(c, [(.2, 0, 1e36), (.001, 0, 0)])
        self.assert_reset(values[0])
        fresh = self.run_c(c, [(.001, 0, 0)])[0]
        self.assertEqual(values[1], fresh)


if __name__ == '__main__':
    unittest.main()
