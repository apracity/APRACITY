import json
import math
import threading
import unittest
from dataclasses import asdict, replace

import numpy as np
from scipy.linalg import expm
from scipy.optimize import brentq, minimize_scalar

from controllab.core.control_core import Config, PID, SimulationCancelled, advance, simulate
from controllab.core.advanced_control import LQRController
from controllab.core.observer import StateObserver
from controllab.core.frequency_analysis import (analyze_frequency, continuous_margins,
                                sampled_loop_response, sampled_plant_response)


def roots(result):
    return np.asarray([complex(*p) for p in result.closed_loop_poles])


def assert_roots(test, actual, expected, atol=1e-9):
    remaining = list(actual)
    test.assertEqual(len(remaining), len(expected))
    for target in expected:
        i = min(range(len(remaining)), key=lambda j: abs(remaining[j]-target))
        test.assertLess(abs(remaining.pop(i)-target), atol)


def actual_pid_matrix(c):
    """Independent executable-core realization [y,I,D_previous,source_previous]."""
    def step(x, reference):
        pid = PID(c.kp, c.ki, c.kd, c.dt, c.tf, 1e9, False, c.b, c.c, 0)
        pid.integral, pid.derivative, pid.previous, pid.ready = x[1], x[2], x[3], True
        u = pid.step(reference, x[0])
        y, _ = advance('first', x[0], 0, u, c.dt, c.gain, c.tau, c.wn, c.zeta)
        return np.array([y, pid.integral, pid.derivative, pid.previous])
    a = np.column_stack([step(x, 0) for x in np.eye(4)])
    return a, step(np.zeros(4), 1)


def actual_luenberger_matrix(c):
    """Execute the core methods; no frequency_analysis realization is reused."""
    controller = LQRController(c)
    observer = StateObserver(c, kind='luenberger', pole_factor=c.observer_pole_factor,
                             process_var=c.observer_q, measurement_var=c.observer_r)
    n = controller.n
    m = math.floor(c.delay/c.dt+1e-9)
    theta = c.delay-m*c.dt
    fractional = theta > 1e-12
    lag = m+int(fractional)
    memory = int(n > 1)
    size = 2*n+memory+lag
    def step(state, reference):
        x = state[:n]
        observer.reset()
        observer._x = state[n:2*n].copy()
        old_velocity = state[2*n] if n > 1 else 0
        u = controller.step(reference, x[0], old_velocity)
        _, new_velocity = observer.update(u, x[0])
        history = state[2*n+memory:]
        y, v = x[0], x[1] if n > 1 else 0
        if fractional:
            y, v = advance(c.model, y, v, history[m], theta, c.gain, c.tau, c.wn, c.zeta)
            applied = u if m == 0 else history[m-1]
            y, v = advance(c.model, y, v, applied, c.dt-theta, c.gain, c.tau, c.wn, c.zeta)
        else:
            applied = u if m == 0 else history[m-1]
            y, v = advance(c.model, y, v, applied, c.dt, c.gain, c.tau, c.wn, c.zeta)
        return np.concatenate(([y] if n == 1 else [y, v], observer._x,
                               [new_velocity] if n > 1 else [],
                               np.concatenate(([u], history[:-1])) if lag else []))
    a = np.column_stack([step(x, 0) for x in np.eye(size)])
    return a, step(np.zeros(size), 1)


class ContinuousReferenceTests(unittest.TestCase):
    def test_third_order_reference_against_independent_scalar_formula(self):
        r = continuous_margins([100], [1, 12, 20, 0])
        wc = r['gain_crossover_hz']*2*math.pi
        # Squaring |100/[jw(jw+2)(jw+10)]|=1 gives x(x+4)(x+100)=10000.
        positive = [x.real for x in np.roots([1, 104, 400, -10000]) if abs(x.imag) < 1e-9 and x.real > 0]
        self.assertAlmostEqual(wc, math.sqrt(positive[0]), places=8)
        self.assertAlmostEqual(r['phase_margin_deg'], 19.907901403375, places=8)
        # Im(s(s+2)(s+10)) vanishes at sqrt(20); |den| there is 240.
        self.assertAlmostEqual(r['phase_crossover_hz']*2*math.pi, math.sqrt(20), places=10)
        self.assertAlmostEqual(r['gain_margin_db'], 20*math.log10(2.4), places=9)

    def test_pure_delay_phase_loss_at_same_unity_crossing(self):
        before = continuous_margins([100], [1, 12, 20, 0])
        after = continuous_margins([100], [1, 12, 20, 0], .05)
        self.assertAlmostEqual(before['gain_crossover_hz'], after['gain_crossover_hz'], places=12)
        expected = 360*before['gain_crossover_hz']*.05
        self.assertAlmostEqual(before['phase_margin_deg']-after['phase_margin_deg'], expected, places=8)

    def test_invalid_continuous_coefficients(self):
        for num, den in (([1], [0]), ([math.nan], [1]), ([], [1])):
            with self.subTest(num=num, den=den), self.assertRaises(ValueError):
                continuous_margins(num, den)


class DiscreteImplementationTests(unittest.TestCase):
    def test_zoh_proportional_nyquist_margin_and_pole_are_exact(self):
        c = Config(kp=2.3, ki=0, tau=.37, dt=.02, gain=1.4)
        r = analyze_frequency(c)
        a = math.exp(-c.dt/c.tau)
        b = c.gain*(1-a)
        self.assertAlmostEqual(r.stats['gain_margin_db'], 20*math.log10((1+a)/(b*c.kp)), places=9)
        self.assertAlmostEqual(r.stats['phase_crossover_hz'], .5/c.dt, places=10)
        assert_roots(self, roots(r), [a-b*c.kp])
        self.assertIs(r.stats['closed_loop_stable'], True)

    def test_critical_sampled_gain_is_marginal_then_unstable(self):
        c = Config(ki=0, dt=.1, tau=.25)
        a = math.exp(-c.dt/c.tau)
        critical = (1+a)/(c.gain*(1-a))
        boundary = analyze_frequency(replace(c, kp=critical))
        unstable = analyze_frequency(replace(c, kp=critical*1.1))
        self.assertIsNone(boundary.stats['closed_loop_stable'])
        self.assertIs(unstable.stats['closed_loop_stable'], False)
        self.assertIsNone(unstable.stats['ms'])
        self.assertIsNone(unstable.stats['bandwidth_hz'])

    def test_pi_poles_include_current_error_integration(self):
        c = Config(kp=1.7, ki=4.3, dt=.02)
        a = math.exp(-c.dt/c.tau)
        b = c.gain*(1-a)
        # (z-a)(z-1)+b[(Kp+Ki*Ts)z-Kp] = 0.
        expected = np.roots([1, -(a+1)+b*(c.kp+c.ki*c.dt), a-b*c.kp])
        assert_roots(self, roots(analyze_frequency(c)), expected)

    def test_measured_derivative_matches_actual_pid_sinusoidal_steady_state(self):
        c = Config(kp=1.7, ki=2.1, kd=.29, tf=.037, dt=.01)
        f = 5
        pid = PID(c.kp, c.ki, c.kd, c.dt, c.tf, 1e9, False)
        measured, output = [], []
        for k in range(4000):
            y = math.cos(2*math.pi*f*k*c.dt)
            out = pid.step(0, y)
            if k >= 2000:
                measured.append(y)
                output.append(out)
        z = np.exp(-2j*np.pi*f*np.arange(2000, 4000)*c.dt)
        actual_cy = -np.dot(output, z)/np.dot(measured, z)
        loop = sampled_loop_response(c, [f])[0][0]
        plant = sampled_plant_response(c, [f])[0][0]
        self.assertLess(abs(actual_cy-loop/plant), 1e-11)

    def test_reference_does_not_get_derivative_kick_transfer(self):
        c = Config(kp=1.7, ki=2.1, kd=.29, tf=.037)
        f = 2.3
        loop, _, tracked, _ = sampled_loop_response(c, [f])
        plant = sampled_plant_response(c, [f])[0][0]
        q = np.exp(-2j*np.pi*f*c.dt)
        cr = c.kp+c.ki*c.dt/(1-q)
        expected = cr*plant/(1+loop[0])
        self.assertAlmostEqual(abs(tracked[0]-expected), 0, places=12)
        self.assertGreater(abs(tracked[0]-loop[0]/(1+loop[0])), .1)

    def test_fractional_delay_matches_independent_continuous_matrix_exponential(self):
        for model in ('first', 'second', 'position', 'double'):
            c = Config(model=model, delay=.0267, dt=.01, gain=1.3)
            if model == 'first':
                ac, bc = np.array([[-1/c.tau]]), np.array([[c.gain/c.tau]])
            elif model == 'second':
                ac, bc = np.array([[0, 1], [-c.wn**2, -2*c.zeta*c.wn]]), np.array([[0], [c.gain*c.wn**2]])
            elif model == 'position':
                ac, bc = np.array([[0, 1], [0, -1/c.tau]]), np.array([[0], [c.gain/c.tau]])
            else:
                ac, bc = np.array([[0, 1], [0, 0]]), np.array([[0], [c.gain]])
            n = len(ac)
            aug = np.block([[ac, bc], [np.zeros((1, n+1))]])
            theta = .0067
            whole, first, last = expm(aug*c.dt), expm(aug*theta), expm(aug*(c.dt-theta))
            old = last[:n, :n] @ first[:n, -1]
            new = last[:n, -1]
            fs = np.array([.13, .71, 4.3, 21.7, 49.7])
            actual_y, actual_v = sampled_plant_response(c, fs)
            for j, f in enumerate(fs):
                z = np.exp(2j*np.pi*f*c.dt)
                expected = np.linalg.solve(z*np.eye(n)-whole[:n, :n], new*z**-2+old*z**-3)
                with self.subTest(model=model, f=f):
                    self.assertLess(abs(actual_y[j]-expected[0]), 2e-10)
                    if n == 2:
                        self.assertLess(abs(actual_v[j]-expected[1]), 2e-10)

    def test_fractional_delay_agrees_with_observed_sinusoidal_time_evolution(self):
        c = Config(delay=.023, dt=.01, tau=.19)
        f = 4
        alpha_old, alpha_new = math.exp(-.003/c.tau), math.exp(-.007/c.tau)
        history, observed = [], []
        y = 0
        for k in range(4000):
            history.append(math.cos(2*math.pi*f*k*c.dt))
            observed.append(y)
            old = history[k-3] if k >= 3 else 0
            new = history[k-2] if k >= 2 else 0
            y = alpha_old*y+c.gain*(1-alpha_old)*old
            y = alpha_new*y+c.gain*(1-alpha_new)*new
        phasor = np.exp(-2j*np.pi*f*np.arange(2000, 4000)*c.dt)
        response = np.dot(observed[2000:], phasor)/np.dot(history[2000:], phasor)
        expected = sampled_plant_response(c, [f])[0][0]
        self.assertLess(abs(response-expected), 1e-12)

    def test_integer_delay_has_exact_phase_and_unchanged_gain(self):
        c = Config(kp=1, ki=0)
        f = np.array([.2, 1, 8])
        before = sampled_plant_response(c, f)[0]
        after = sampled_plant_response(replace(c, delay=.07), f)[0]
        np.testing.assert_allclose(after/before, np.exp(-2j*np.pi*f*.07), atol=1e-12)

    def test_cascade_poles_match_independent_three_state_matrix(self):
        c = Config(model='position', cascade=True, kp=2.1, ki=0, inner_kp=1.7, inner_ki=5)
        a = math.exp(-c.dt/c.tau)
        ap = np.array([[1, c.tau*(1-a)], [0, a]])
        bp = np.array([c.gain*(c.dt-c.tau*(1-a)), c.gain*(1-a)])
        g = c.inner_kp+c.inner_ki*c.dt
        urow = np.array([-g*c.kp, -g, 1.])
        expected = np.zeros((3, 3))
        expected[:2, :2] = ap
        expected[:2] += bp[:, None]*urow
        expected[2] = [-c.inner_ki*c.dt*c.kp, -c.inner_ki*c.dt, 1]
        r = analyze_frequency(c)
        assert_roots(self, roots(r), np.linalg.eigvals(expected))
        self.assertIs(r.stats['inner_loop']['closed_loop_stable'], True)
        self.assertIn('理想速度', ' '.join(r.warnings))

    def test_cascade_outer_transfer_obeys_both_loops(self):
        c = Config(model='position', cascade=True, kp=3, ki=.4, kd=.1, inner_kp=2, inner_ki=8)
        f = 1.3
        py, pv = sampled_plant_response(c, [f])
        q = np.exp(-2j*np.pi*f*c.dt)
        ci = c.inner_kp+c.inner_ki*c.dt/(1-q)
        cr = c.kp+c.ki*c.dt/(1-q)
        cy = cr+c.kd/(c.tf+c.dt)*(1-q)/(1-c.tf/(c.tf+c.dt)*q)
        loop, sensitivity, tracked, inner = sampled_loop_response(c, [f])
        self.assertLess(abs(inner[0]-ci*pv[0]), 1e-12)
        self.assertLess(abs(loop[0]-cy*ci*py[0]/(1+ci*pv[0])), 1e-12)
        self.assertLess(abs(tracked[0]-cr*ci*py[0]/(1+ci*pv[0]+cy*ci*py[0])), 1e-12)

    def test_cascade_near_unit_slow_integrator_is_not_cancelled_as_position_state(self):
        for ki in (1e-8, 1e-12):
            c = Config(model='position', cascade=True, kp=3, ki=0, inner_kp=2, inner_ki=ki)
            with self.subTest(inner_ki=ki):
                r = analyze_frequency(c)
                self.assertIsNone(r.stats['closed_loop_stable'])
                self.assertIsNone(r.stats['inner_loop']['closed_loop_stable'])
                self.assertGreater(r.stats['inner_loop']['spectral_radius'], 1-1e-9)

    def test_all_delay_phase_crossings_are_retained(self):
        c = Config(kp=2, ki=0, delay=.5, dt=.01)
        r = analyze_frequency(c)
        # At Nyquist the ZOH contributes -180 deg, plus 50*pi delay.
        # The loop passes each odd -180 branch; monotone phase gives 26 crossings.
        self.assertEqual(len(r.stats['phase_crossings']), 26)
        phases = [p['phase_deg'] for p in r.stats['phase_crossings']]
        self.assertEqual(phases, [-180-360*i for i in range(26)])
        self.assertEqual(r.stats['phase_crossings'][-1]['frequency_hz'], 50)

    def test_two_unity_crossings_near_resonance_are_both_preserved(self):
        c = Config(model='second', zeta=.01, kp=.03, ki=0)
        r = analyze_frequency(c)
        crossings = r.stats['gain_crossings']
        self.assertEqual(len(crossings), 2)
        self.assertLess(crossings[0]['frequency_hz'], c.wn/(2*math.pi))
        self.assertGreater(crossings[1]['frequency_hz'], c.wn/(2*math.pi))
        for crossing in crossings:
            actual = sampled_loop_response(c, [crossing['frequency_hz']])[0][0]
            self.assertAlmostEqual(abs(actual), 1, places=9)
        self.assertEqual(r.stats['phase_margin_deg'], min(x['phase_margin_deg'] for x in crossings))

    def test_gain_margin_detects_unit_circle_instability_not_continuous_substitute(self):
        c = Config(kp=2, ki=0, dt=.1, tau=.25)
        r = analyze_frequency(c)
        factor = 10**(r.stats['gain_margin_db']/20)
        below = analyze_frequency(replace(c, kp=c.kp*factor*.99))
        above = analyze_frequency(replace(c, kp=c.kp*factor*1.01))
        self.assertIs(below.stats['closed_loop_stable'], True)
        self.assertIs(above.stats['closed_loop_stable'], False)

    def test_ms_resolves_extremely_narrow_closed_loop_resonance(self):
        # Independent expm + pole-scaled optimization reference. A fixed log grid
        # misses this peak by orders of magnitude; a near-zero damping is due to
        # feedback here, not to an open-loop lightly-damped plant.
        c = Config(model='second', kp=28.170167459068285, ki=0, kd=0,
                   dt=.01, wn=5, zeta=.35, gain=1)
        r = analyze_frequency(c)
        expected_ms = 75156364.21538231
        self.assertIs(r.stats['closed_loop_stable'], True)
        self.assertLess(abs(r.stats['ms']/expected_ms-1), 1e-4)
        self.assertAlmostEqual(r.stats['ms_frequency_hz'], 4.272976443254054, places=6)

    def test_near_phase_tangent_contains_two_distinct_hidden_crossings(self):
        c = Config(model='second', kp=1, ki=20, kd=.034562410612986434,
                   tf=.02, wn=5, zeta=.35, dt=.01)
        r = analyze_frequency(c)
        close = [x for x in r.stats['phase_crossings'] if 5 < x['frequency_hz'] < 7]
        self.assertEqual(len(close), 2)
        expected = [5.989936962018974, 5.990163422762267]
        for crossing, frequency in zip(close, expected):
            self.assertAlmostEqual(crossing['frequency_hz'], frequency, places=7)
            value = sampled_loop_response(c, [crossing['frequency_hz']])[0][0]
            self.assertLess(abs(value.imag)/abs(value), 1e-10)
            self.assertLess(value.real, 0)
            self.assertEqual(crossing['kind'], 'crossing')

    def test_phase_tangent_has_single_disclosed_numerical_touch(self):
        # Independently solve Im(N/D)=0 and Im(d(N/D)/dlog(f))=0 using
        # continuous augmented expm -> ZOH polynomial and analytic derivatives.
        # Stationary solution: f=5.9900501917718, kd=.034562410594976986.
        c = Config(model='second', kp=1, ki=20, kd=.034562410594976986)
        r = analyze_frequency(c)
        touch = [x for x in r.stats['phase_crossings'] if 5 < x['frequency_hz'] < 7]
        self.assertEqual(len(touch), 1)
        self.assertAlmostEqual(touch[0]['frequency_hz'], 5.9900501917718, places=5)
        self.assertEqual(touch[0]['kind'], 'tangent_within_tolerance')
        residuals = r.stats['phase_touches_within_tolerance']
        self.assertEqual(len(residuals), 1)
        self.assertLessEqual(abs(residuals[0]['residual']), residuals[0]['tolerance'])

    def test_near_tangent_without_real_crossing_does_not_invent_one(self):
        kd = .034562410612986434
        for factor in (1-1e-7, 1-1e-4):
            c = Config(model='second', kp=1, ki=20, kd=kd*factor)
            r = analyze_frequency(c)
            with self.subTest(factor=factor):
                self.assertEqual([x for x in r.stats['phase_crossings'] if 5 < x['frequency_hz'] < 7], [])
                self.assertEqual(r.stats['phase_touches_within_tolerance'], [])

    def test_hidden_phase_crossing_can_limit_reported_gain_margin(self):
        scale = 1/.0313841855863
        c = Config(model='second', gain=scale, kp=1, ki=20, kd=.034562410612986434)
        r = analyze_frequency(c)
        self.assertLess(abs(r.stats['gain_margin_db']), 1e-6)
        self.assertAlmostEqual(r.stats['phase_crossover_hz'], 5.989936962018974, places=6)
        # This scaling places L=-1 at that crossing: the expected condition is
        # UNIT-CIRCLE BOUNDARY, not strictly unstable. Independently construct a
        # one-step matrix by executing the actual PID and analytic plant, using
        # [y,v,I_previous,D_previous,y_previous] as states.
        actual_matrix = np.zeros((5, 5))
        for j in range(5):
            x = np.eye(5)[:, j]
            pid = PID(c.kp, c.ki, c.kd, c.dt, c.tf, 1e9, False)
            pid.integral, pid.derivative, pid.previous, pid.ready = x[2], x[3], x[4], True
            u = pid.step(0, x[0])
            y, v = advance(c.model, x[0], x[1], u, c.dt, c.gain, c.tau, c.wn, c.zeta)
            actual_matrix[:, j] = [y, v, pid.integral, pid.derivative, pid.previous]
        direct_poles = list(np.linalg.eigvals(actual_matrix))
        self.assertAlmostEqual(float(max(abs(np.asarray(direct_poles)))), 1, places=10)
        self.assertLess(abs(r.stats['spectral_radius']-1), 1e-9)
        # The explicit previous-measurement realization has one redundant z=0
        # mode; the minimal derivative-filter realization omits only that mode.
        direct_poles.pop(min(range(5), key=lambda i: abs(direct_poles[i])))
        assert_roots(self, roots(r), direct_poles)
        self.assertIsNone(r.stats['closed_loop_stable'])

    def test_hidden_unity_pair_is_not_collapsed_to_one_numerical_touch(self):
        ac = np.array([[0., 1., 0.], [-25., -3.5, 25.], [0., 0., 0.]])
        full = expm(ac*.01)
        a, b = full[:2, :2], full[:2, 2]
        def plant(f):
            return np.linalg.solve(np.exp(2j*np.pi*f*.01)*np.eye(2)-a, b)[0]
        peak = minimize_scalar(lambda f: -abs(plant(f)), bounds=(.3, .9), method='bounded',
                               options={'xatol': 1e-14})
        kp = (1+1e-9)/abs(plant(peak.x))
        c = Config(model='second', kp=kp, ki=0)
        r = analyze_frequency(c)
        actual = [x['frequency_hz'] for x in r.stats['gain_crossings']]
        expected = [brentq(lambda f: abs(kp*plant(f))-1, peak.x*.99, peak.x, xtol=1e-13),
                    brentq(lambda f: abs(kp*plant(f))-1, peak.x, peak.x*1.01, xtol=1e-13)]
        self.assertEqual(len(actual), 2)
        np.testing.assert_allclose(actual, expected, atol=1e-8, rtol=0)
        below = analyze_frequency(replace(c, kp=(1-1e-9)/abs(plant(peak.x))))
        self.assertEqual(below.stats['gain_crossings'], [])


class StateFeedbackTests(unittest.TestCase):
    def test_lqr_actual_discrete_poles_match_scalar_riccati_formula(self):
        c = Config(controller='lqr', model='first')
        a = math.exp(-c.dt/c.tau)
        b = c.gain*(1-a)
        middle = c.effort*(1-a*a)-c.qy*b*b
        p = (-middle+math.sqrt(middle**2+4*b*b*c.qy*c.effort))/(2*b*b)
        k = b*p*a/(c.effort+b*b*p)
        r = analyze_frequency(c)
        assert_roots(self, roots(r), [a-b*k])
        self.assertEqual(r.magnitude_db, [])
        self.assertIsNone(r.stats['phase_margin_deg'])
        self.assertIs(r.stats['closed_loop_stable'], True)
        pole = a-b*k
        cosine = (1+pole*pole-2*(1-pole)**2)/(2*pole)
        expected_bw = math.acos(cosine)/(2*math.pi*c.dt)
        self.assertAlmostEqual(r.stats['bandwidth_hz'], expected_bw, places=8)

    def test_lqr_execution_delay_is_included_in_actual_poles(self):
        c = Config(controller='lqr', delay=.01, dt=.01)
        r = analyze_frequency(c)
        a = math.exp(-c.dt/c.tau)
        b = c.gain*(1-a)
        k = r.stats['feedback_gain'][0]
        assert_roots(self, roots(r), np.linalg.eigvals([[a, b], [-k, 0]]))

    def test_mpc_terminal_reference_does_not_claim_actual_stability_or_margins(self):
        r = analyze_frequency(Config(controller='mpc', delay=.3))
        self.assertIsNone(r.stats['closed_loop_stable'])
        self.assertIsNone(r.stats['spectral_radius'])
        self.assertIsNone(r.stats['gain_margin_db'])
        self.assertIs(r.stats['terminal_lqr_stable'], True)
        self.assertEqual(r.method, 'mpc_terminal_lqr')
        self.assertEqual(r.f_hz, [])
        self.assertIn('不代表', ' '.join(r.warnings))

    def test_luenberger_full_poles_match_actual_update_order_with_fractional_delay(self):
        for model in ('first', 'second', 'position', 'double'):
            for delay in (0., .023):
                c = Config(controller='lqr', model=model, observer='luenberger',
                           observer_pole_factor=3.5, delay=delay, limit=10000)
                a, _ = actual_luenberger_matrix(c)
                r = analyze_frequency(c)
                with self.subTest(model=model, delay=delay):
                    assert_roots(self, roots(r), np.linalg.eigvals(a), atol=2e-8)
                    self.assertFalse(r.stats['ideal_state_feedback'])
                    self.assertEqual(r.stats['pole_basis'], 'actual_luenberger_previous_posterior_velocity_and_delay')

    def test_luenberger_tracking_curve_and_bandwidth_match_core_matrix(self):
        c = Config(controller='lqr', model='position', observer='luenberger', limit=10000)
        a, b = actual_luenberger_matrix(c)
        r = analyze_frequency(c)
        def response(f):
            z = np.exp(2j*np.pi*f*c.dt)
            return np.linalg.solve(z*np.eye(len(a))-a, b)[0]
        indices = np.linspace(0, len(r.f_hz)-1, 29, dtype=int)
        for index in indices:
            expected = 20*math.log10(abs(response(r.f_hz[index])))
            self.assertAlmostEqual(r.closed_loop_db[index], expected, places=5)
        self.assertIs(r.stats['closed_loop_stable'], True)
        self.assertAlmostEqual(abs(response(r.stats['bandwidth_hz'])), 1/math.sqrt(2), places=7)
        ideal = analyze_frequency(replace(c, observer='off'))
        self.assertGreater(abs(r.stats['bandwidth_hz']-ideal.stats['bandwidth_hz']), .001)

    def test_luenberger_matrix_replays_actual_simulate_from_zero(self):
        c = Config(controller='lqr', model='second', observer='luenberger',
                   signal='sine', frequency=1.2, target=.3, delay=.023, duration=2, limit=10000)
        a, b = actual_luenberger_matrix(c)
        expected = []
        x = np.zeros(len(a))
        trace = simulate(c)
        for reference in trace.r:
            expected.append(x[0])
            x = a @ x+b*reference
        np.testing.assert_allclose(trace.y, expected, rtol=2e-10, atol=2e-11)

    def test_kalman_startup_is_time_varying_and_does_not_claim_actual_poles(self):
        c = Config(controller='lqr', model='position', observer='kalman')
        observer = StateObserver(c, kind='kalman', process_var=c.observer_q,
                                 measurement_var=c.observer_r)
        observer.update(.1, .2)
        first_gain = observer._last_gain.copy()
        observer.update(.1, .2)
        self.assertGreater(np.max(abs(first_gain-observer._last_gain)), .01)
        r = analyze_frequency(c)
        self.assertIsNone(r.stats['closed_loop_stable'])
        self.assertIsNone(r.stats['spectral_radius'])
        self.assertIsNone(r.stats['bandwidth_hz'])
        self.assertEqual(r.closed_loop_poles, [])
        self.assertEqual(r.closed_loop_db, [])
        self.assertEqual(r.stats['pole_basis'], 'unknown_kalman_startup_time_varying')
        self.assertIn('时变', r.explanation)
        json.dumps(asdict(r), allow_nan=False)

    def test_mpc_observer_remains_explicit_terminal_reference_only(self):
        for observer in ('luenberger', 'kalman'):
            r = analyze_frequency(Config(controller='mpc', model='second', observer=observer))
            self.assertIsNone(r.stats['closed_loop_stable'])
            self.assertTrue(r.stats['terminal_reference_ideal_state_feedback'])
            self.assertFalse(r.stats['ideal_state_feedback'])
            self.assertIn('观测器', ' '.join(r.warnings))


class TwoDegreeOfFreedomTests(unittest.TestCase):
    def test_nondefault_reference_weights_match_executable_pid_transfer(self):
        c = Config(kp=1.8, ki=3.2, kd=.035, tf=.03, b=.35, c=.6)
        a, b = actual_pid_matrix(c)
        f = np.array([.03, .3, 2, 10, 40])
        _, _, tracked, _ = sampled_loop_response(c, f)
        for frequency, actual in zip(f, tracked):
            z = np.exp(2j*np.pi*frequency*c.dt)
            expected = np.linalg.solve(z*np.eye(4)-a, b)[0]
            self.assertLess(abs(actual-expected), 1e-11)

    def test_weighted_reference_bandwidth_matches_core_matrix(self):
        c = Config(kp=1.8, ki=3.2, kd=.035, tf=.03, b=.35, c=.6)
        a, b = actual_pid_matrix(c)
        def response(frequency):
            z = np.exp(2j*np.pi*frequency*c.dt)
            return np.linalg.solve(z*np.eye(4)-a, b)[0]
        dc = np.linalg.solve(np.eye(4)-a, b)[0]
        grid = np.geomspace(.0001, 50, 2000)
        levels = np.asarray([abs(response(f)) for f in grid])-abs(dc)/math.sqrt(2)
        index = np.where((levels[:-1] >= 0) & (levels[1:] < 0))[0][0]
        expected = brentq(lambda f: abs(response(f))-abs(dc)/math.sqrt(2), grid[index], grid[index+1])
        r = analyze_frequency(c)
        self.assertAlmostEqual(r.stats['bandwidth_hz'], expected, places=8)
        default = analyze_frequency(replace(c, b=1, c=0))
        self.assertGreater(abs(r.stats['bandwidth_hz']-default.stats['bandwidth_hz']), .01)

    def test_setpoint_weights_do_not_change_return_ratio_or_closed_loop_poles(self):
        c = Config(kp=1.8, ki=3.2, kd=.035, tf=.03, b=.35, c=.6)
        weighted, default = analyze_frequency(c), analyze_frequency(replace(c, b=1, c=0))
        self.assertEqual(weighted.magnitude_db, default.magnitude_db)
        self.assertEqual(weighted.phase_deg, default.phase_deg)
        self.assertEqual(weighted.closed_loop_poles, default.closed_loop_poles)
        self.assertEqual(weighted.stats['phase_margin_deg'], default.stats['phase_margin_deg'])
        self.assertEqual(weighted.stats['gain_margin_db'], default.stats['gain_margin_db'])
        self.assertNotEqual(weighted.closed_loop_db, default.closed_loop_db)

    def test_integral_separation_is_disclosed_as_integrator_active_local_model(self):
        c = Config(integral_separation=.01, target=2, limit=10)
        local = analyze_frequency(c)
        baseline = analyze_frequency(replace(c, integral_separation=0))
        self.assertEqual(local.closed_loop_poles, baseline.closed_loop_poles)
        self.assertEqual(local.stats['linearization_basis'], 'unsaturated_integrator_active')
        self.assertIn('局部线性化', ' '.join(local.warnings))
        self.assertIn('非线性全局', ' '.join(local.warnings))
        # Large-error startup lives outside the local region and can differ.
        frozen, active = simulate(c), simulate(replace(c, integral_separation=0))
        self.assertGreater(abs(frozen.y[-1]-active.y[-1]), .3)


class ContractsAndLimitsTests(unittest.TestCase):
    def test_every_controller_and_model_exports_strict_json(self):
        for controller in ('pid', 'lqr', 'mpc'):
            for model in ('first', 'second', 'position', 'double'):
                with self.subTest(controller=controller, model=model):
                    result = analyze_frequency(Config(controller=controller, model=model))
                    text = json.dumps(asdict(result), allow_nan=False)
                    self.assertNotIn('NaN', text)
                    self.assertEqual(result.stats['fs_hz'], 100)
                    if result.f_hz:
                        self.assertLessEqual(max(result.f_hz), result.stats['nyquist_hz'])

    def test_zero_controller_has_no_invented_crossover(self):
        r = analyze_frequency(Config(kp=0, ki=0, kd=0))
        self.assertEqual(r.stats['gain_crossings'], [])
        self.assertEqual(r.stats['phase_crossings'], [])
        self.assertIsNone(r.stats['phase_margin_deg'])
        self.assertIsNone(r.stats['bandwidth_hz'])
        self.assertTrue(all(value == -300 for value in r.closed_loop_db))

    def test_unity_gain_continuum_is_not_reported_as_no_crossing(self):
        c = Config(kp=1, ki=0, tf=0)
        a = math.exp(-c.dt/c.tau)
        b = c.gain*(1-a)
        c.kd = a*c.dt/b
        # Exact pole cancellation yields L(z)=1/z, whose gain is unity everywhere.
        r = analyze_frequency(c)
        self.assertEqual(r.stats['phase_margin_status'], 'continuum')
        self.assertEqual(r.stats['gain_crossings'], [])
        self.assertIsNone(r.stats['phase_margin_deg'])
        self.assertIsNone(r.stats['closed_loop_stable'])
        self.assertLess(max(abs(x) for x in r.magnitude_db), 1e-8)

    def test_absent_unity_crossing_is_none_and_not_infinite_guarantee(self):
        r = analyze_frequency(Config(kp=.2, ki=0))
        self.assertIsNone(r.stats['phase_margin_deg'])
        self.assertEqual(r.stats['phase_margin_status'], 'no_crossing')
        self.assertGreater(r.stats['gain_margin_db'], 0)

    def test_delay_resource_limit_does_not_claim_stability(self):
        c = Config(delay=10, dt=.0001, duration=.1)
        r = analyze_frequency(c)
        self.assertIsNone(r.stats['closed_loop_stable'])
        self.assertEqual(r.closed_loop_poles, [])
        self.assertFalse(r.stats['crossing_search_complete'])
        self.assertIsNone(r.stats['ms'])
        self.assertLess(len(r.f_hz), 25000)

    def test_extreme_cascade_delay_limits_both_loop_checks_and_phase_winding(self):
        c = Config(model='position', cascade=True, ki=0, delay=10, dt=.0001, duration=.1)
        r = analyze_frequency(c)
        self.assertIsNone(r.stats['closed_loop_stable'])
        self.assertIsNone(r.stats['inner_loop']['closed_loop_stable'])
        self.assertEqual(r.stats['inner_loop']['phase_margin_status'], 'coverage_limited')
        self.assertEqual(r.stats['phase_representation'], 'principal_wrapped')
        self.assertTrue(all(-180 <= phase <= 180 for phase in r.phase_deg))
        self.assertLess(len(r.f_hz), 25000)

    def test_cancellation_and_bad_frequency_inputs(self):
        event = threading.Event()
        event.set()
        with self.assertRaises(SimulationCancelled):
            analyze_frequency(Config(), event)
        for f in ([-1], [0], [50], [math.nan]):
            with self.subTest(f=f), self.assertRaises(ValueError):
                sampled_plant_response(Config(), f)
        with self.assertRaisesRegex(ValueError, 'PID'):
            sampled_loop_response(Config(controller='lqr'), [1])

    def test_bandwidth_uses_reference_path_and_fs_ratio(self):
        c = Config(kp=2, ki=0)
        r = analyze_frequency(c)
        bw = r.stats['bandwidth_hz']
        at_bw = sampled_loop_response(c, [bw])[2][0]
        dc_gain = c.gain*c.kp/(1+c.gain*c.kp)
        self.assertAlmostEqual(abs(at_bw), dc_gain/math.sqrt(2), places=9)
        self.assertAlmostEqual(r.stats['fs_over_bandwidth'], 1/(c.dt*bw), places=10)


if __name__ == '__main__':
    unittest.main()
