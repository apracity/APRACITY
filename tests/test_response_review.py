"""Independent sampled closed-loop fixtures, not saved app simulation outputs."""

import copy
import json
import math
import random
import threading
import unittest
from dataclasses import asdict, replace
from unittest.mock import patch

import numpy as np
from scipy.linalg import expm

from controllab.core.control_core import Config, SimulationCancelled, simulate
from controllab.core.response_review import compare_recording, refine_from_recording


class IndependentPID:
    def __init__(self, kp, ki, kd, dt, tf, limit, aw):
        self.kp, self.ki, self.kd, self.dt, self.tf, self.limit, self.aw = kp, ki, kd, dt, tf, limit, aw
        self.integral, self.derivative, self.previous = 0., 0., None

    def step(self, r, y):
        raw = 0. if self.previous is None else -(y-self.previous)/self.dt
        self.previous = y
        self.derivative = (self.tf*self.derivative+self.dt*raw)/(self.tf+self.dt)
        addition = self.ki*self.dt*(r-y)
        proposal = self.kp*(r-y)+self.integral+addition+self.kd*self.derivative
        if not (self.aw and (proposal > self.limit and addition > 0 or proposal < -self.limit and addition < 0)):
            self.integral += addition
        return min(self.limit, max(-self.limit, self.kp*(r-y)+self.integral+self.kd*self.derivative))


def recorded_loop(config, refs, offset=0., initial_y=None, initial_rate=0., actual_gain=None,
                  actual_tau=None, measured_noise=0., origin=0.):
    """Independent expm plant with event-by-event delayed input and manual PID.

    Returns sampled measurements y, control commands u, and the supplied actual
    reference. Noise affects both device feedback and recorded y.
    """
    c = config
    gain = c.gain if actual_gain is None else actual_gain
    tau = c.tau if actual_tau is None else actual_tau
    if c.model == "first":
        a, b = np.array([[-1/tau]]), np.array([[gain/tau]])
        state = np.array([0. if initial_y is None else initial_y-offset])
    else:
        a = {"second": [[0, 1], [-c.wn**2, -2*c.zeta*c.wn]],
             "position": [[0, 1], [0, -1/tau]], "double": [[0, 1], [0, 0]]}[c.model]
        b = {"second": [[0], [gain*c.wn**2]], "position": [[0], [gain/tau]],
             "double": [[0], [gain]]}[c.model]
        a, b = np.asarray(a, dtype=float), np.asarray(b, dtype=float)
        state = np.array([0. if initial_y is None else initial_y-offset, initial_rate])
    augmented = np.block([[a, b], [np.zeros((1, len(state)+1))]])
    matrices = {}
    def evolve(span, command):
        key = round(span, 12)
        if key not in matrices:
            matrices[key] = expm(augmented*span)
        return (matrices[key] @ np.append(state, command))[:-1]
    outer = IndependentPID(c.kp, c.ki, c.kd, c.dt, c.tf, c.rate_limit if c.cascade else c.limit, c.antiwindup)
    inner = IndependentPID(c.inner_kp, c.inner_ki, 0., c.dt, c.tf, c.limit, c.antiwindup)
    advanced = None
    if c.controller != "pid":
        from controllab.core.advanced_control import make_controller
        advanced = make_controller(c)
    rng, commands, outputs = random.Random(293), [], []
    times = [k*c.dt for k in range(len(refs))]
    for k, time in enumerate(times):
        observed = float(state[0])+rng.gauss(0., measured_noise)
        velocity = float(state[1]) if len(state) > 1 else 0.
        command = advanced.step(refs[k]-offset, observed, velocity) if advanced else outer.step(refs[k]-offset, observed)
        if c.cascade:
            command = inner.step(command, velocity)
        outputs.append(observed+offset)
        commands.append(command)
        if k+1 == len(refs):
            break
        end = times[k+1]
        cuts = [time]+[tj+c.delay for tj in times[:k+1] if time+1e-12 < tj+c.delay < end-1e-12]+[end]
        for lo, hi in zip(cuts, cuts[1:]):
            idx = math.floor(((lo+hi)/2-c.delay)/c.dt+1e-10)
            state = evolve(hi-lo, commands[idx] if idx >= 0 else 0.)
    return {"t": [v+origin for v in times], "r": list(refs), "y": outputs, "u": commands,
            "source": {"name": "独立闭环生成记录", "device_config_confirmed": True}, "initial_rate": initial_rate}


def comparison(record, c, offset=0., **kwargs):
    return compare_recording(record["t"], record["r"], record["y"], record["u"], c,
                             offset, record.get("initial_rate"), source=record.get("source"), **kwargs)


def refinement_fixture(**changes):
    base = replace(Config(kp=.3, ki=.5, kd=0., dt=.02, duration=6, delay=.04, limit=2,
                          gain=1., tau=.4), **changes)
    rng, refs, level = random.Random(921), [], .3
    for k in range(800):
        if k % 41 == 0:
            level = .3+rng.uniform(-.5, .9)
        refs.append(level)
    return base, recorded_loop(base, refs, offset=.3, actual_gain=1.6, actual_tau=.3)


class ResponseComparisonTests(unittest.TestCase):
    def test_arbitrary_reference_independent_plant_and_pid_align(self):
        c = Config(dt=.02, duration=4, kp=.8, ki=2, kd=.03, limit=2, gain=1.4, tau=.3)
        refs = [.2 if k < 30 else .8 if k < 90 else -.3+.1*math.sin(k*.07) for k in range(201)]
        record = recorded_loop(c, refs)
        review = comparison(record, c)
        self.assertLess(review.stats["output_rmse"], 2e-13)
        self.assertLess(review.stats["control_rmse"], 2e-12)
        self.assertEqual(review.r, refs)
        self.assertEqual(review.stats["reference_kind"], "trajectory")
        self.assertIsNone(review.stats["real"]["overshoot"])
        self.assertIsNone(review.stats["model"]["settling"])

    def test_integer_and_fractional_transport_delay_keep_sample_alignment(self):
        for delay in (0., .04, .055):
            c = Config(dt=.02, duration=2, delay=delay, kp=.5, ki=1, kd=.01)
            with self.subTest(delay=delay):
                review = comparison(recorded_loop(c, [1.]*101), c)
                self.assertLess(review.stats["output_rmse"], 1e-13)
                self.assertLess(review.stats["control_rmse"], 1e-12)
                for k in range(1, math.floor(delay/c.dt)+1):
                    self.assertEqual(review.model_y[k], 0.)

    def test_initial_output_offset_and_nonzero_time_origin_are_preserved(self):
        c = Config(dt=.02, duration=2, delay=.035)
        record = recorded_loop(c, [3.7]*101, offset=3., initial_y=3.2, origin=738.4)
        review = comparison(record, c, offset=3.)
        self.assertEqual(review.t, record["t"])
        self.assertEqual(review.model_y[0], 3.2)
        self.assertLess(review.stats["output_rmse"], 2e-12)
        wrong_offset = comparison(record, c)
        self.assertGreater(wrong_offset.stats["output_rmse"], .2)
        self.assertIn("offset", review.explanation)

    def test_position_cascade_and_second_order_initial_velocity(self):
        cases = [Config(model="position", cascade=True, kp=2, ki=.1, inner_kp=2, inner_ki=5,
                        dt=.02, duration=2, delay=.015),
                 Config(model="second", kp=1, ki=.7, kd=.2, dt=.02, duration=2, delay=.04)]
        for c in cases:
            with self.subTest(model=c.model):
                record = recorded_loop(c, [.5]*101, offset=.3, initial_y=.4, initial_rate=.15)
                review = comparison(record, c, offset=.3)
                self.assertLess(review.stats["output_rmse"], 2e-12)
                self.assertLess(review.stats["control_rmse"], 2e-11)
                self.assertEqual(review.initial_rate, .15)

    def test_lqr_mpc_use_same_reference_and_independent_zoh_plant(self):
        for controller in ("lqr", "mpc"):
            c = Config(controller=controller, model="position", dt=.02, duration=1,
                       delay=.025, horizon=8, limit=1., gain=1.2, tau=.3)
            refs = [.3 if k < 20 else -.2 for k in range(51)]
            with self.subTest(controller=controller):
                review = comparison(recorded_loop(c, refs, offset=.1, initial_rate=.04), c, offset=.1)
                self.assertLess(review.stats["output_rmse"], 1e-9)
                self.assertLess(review.stats["control_rmse"], 1e-8)
                self.assertTrue(all(abs(u) <= c.limit+1e-12 for u in review.model_u))

    def test_no_actual_output_or_input_is_fed_into_prediction_after_initial_state(self):
        c = Config(dt=.02, duration=2)
        record = recorded_loop(c, [.7]*101)
        first = comparison(record, c)
        for k in range(1, len(record["y"])):
            record["y"][k] += .05*math.sin(k*.2)
            record["u"][k] += .1
        second = comparison(record, c)
        self.assertEqual(first.model_y, second.model_y)
        self.assertEqual(first.model_u, second.model_u)
        independent_rmse = math.sqrt(sum((a-b)**2 for a, b in zip(record["y"], second.model_y))/101)
        self.assertAlmostEqual(second.stats["output_rmse"], independent_rmse, places=14)
        self.assertGreater(second.stats["control_rmse"], .09)

    def test_noise_is_visible_not_presented_as_model_validation(self):
        c = Config(dt=.02, duration=2)
        record = recorded_loop(c, [.7]*101, measured_noise=.01)
        review = comparison(record, c)
        self.assertGreater(review.stats["output_rmse"], .007)
        self.assertGreater(review.stats["control_rmse"], .01)
        self.assertTrue(any("不能据此证明" in warning for warning in review.warnings))

    def test_unknown_initial_velocity_is_disclosed_and_synthetic_conditions_omitted(self):
        c = Config(model="double", kp=2, ki=0, kd=1, dt=.02, duration=2)
        record = recorded_loop(c, [.5]*101, initial_rate=.1)
        record.pop("initial_rate")
        review = comparison(record, c)
        self.assertEqual(review.stats["initial_rate_source"], "estimated_first_points")
        self.assertTrue(any("前 4 个" in warning for warning in review.warnings))
        alternate = comparison(record, replace(c, noise=.3, disturbance=2.))
        self.assertEqual(review.model_y, alternate.model_y)
        self.assertEqual(review.model_u, alternate.model_u)

    def test_configuration_and_record_provenance_are_private_finite_copies(self):
        c = Config(dt=.02, duration=2)
        record = recorded_loop(c, [.5]*101)
        original = copy.deepcopy(record)
        review = comparison(record, c)
        json.dumps(asdict(review), allow_nan=False)
        c.kp = 7
        record["source"]["name"] = "changed"
        record["r"][0] = 4
        self.assertNotEqual(review.config.kp, 7)
        self.assertEqual(review.source, original["source"])
        self.assertEqual(review.r, original["r"])

    def test_missing_u_wrong_lengths_nonfinite_non_numeric_and_irregular_time_rejected(self):
        c = Config(dt=.02, duration=2)
        base = recorded_loop(c, [.5]*101)
        mutations = [lambda r: r.update(u=[]), lambda r: r["y"].pop(),
                     lambda r: r["y"].__setitem__(3, float("nan")),
                     lambda r: r["u"].__setitem__(3, float("inf")),
                     lambda r: r["r"].__setitem__(3, "1"),
                     lambda r: r["t"].__setitem__(3, r["t"][2]),
                     lambda r: r["t"].__setitem__(3, r["t"][3]+.001),
                     lambda r: r["y"].__setitem__(3, True),
                     lambda r: r.update(source={"device_config_confirmed": []})]
        for mutate in mutations:
            record = copy.deepcopy(base)
            mutate(record)
            with self.subTest(mutate=mutate), self.assertRaises(ValueError):
                comparison(record, c)
        with self.assertRaisesRegex(ValueError, "Ts=.*不一致"):
            comparison(base, replace(c, dt=.025))

    def test_constant_and_single_step_have_classic_finite_window_metrics(self):
        c = Config(dt=.02, duration=2)
        for refs, kind in (([.6]*101, "constant"), ([0.]*20+[.6]*81, "step")):
            review = comparison(recorded_loop(c, refs), c)
            self.assertEqual(review.stats["reference_kind"], kind)
            self.assertIsNotNone(review.stats["real"]["overshoot"])
            self.assertGreater(review.stats["real"]["rmse"], 0)

    def test_accepted_small_timestamp_jitter_is_preserved_and_drives_exact_decay(self):
        c = Config(dt=.02, duration=1, kp=0, ki=0, kd=0, tau=.3)
        times = [2.+k*.02+(0.000002 if k % 2 else 0.) for k in range(51)]
        outputs = [.4*math.exp(-(t-times[0])/.3) for t in times]
        review = compare_recording(times, [.1]*51, outputs, [0.]*51, c)
        self.assertEqual(review.t, times)
        np.testing.assert_allclose(review.model_y, outputs, atol=2e-15, rtol=0)
        self.assertEqual(review.config.dt, .02)

    def test_validation_still_runs_before_pre_cancel_and_unknown_provenance_is_explicit(self):
        c = Config(dt=.02, duration=2)
        record = recorded_loop(c, [.5]*101)
        event = threading.Event()
        event.set()
        with self.assertRaisesRegex(ValueError, "dt"):
            comparison(record, replace(c, dt=0), cancel_event=event)
        record.pop("source")
        review = comparison(record, c)
        self.assertFalse(review.stats["device_config_confirmed"])
        self.assertTrue(any("未确认" in warning for warning in review.warnings))

    def test_pre_and_mid_loop_cancel_raise_without_partial_result(self):
        c = Config(dt=.02, duration=2)
        record = recorded_loop(c, [.5]*101)
        event = threading.Event()
        event.set()
        with self.assertRaises(SimulationCancelled):
            comparison(record, c, cancel_event=event)
        class CancelAt:
            def __init__(self):
                self.count = 0
            def is_set(self):
                self.count += 1
                return self.count == 17
        event, result = CancelAt(), {}
        with self.assertRaises(SimulationCancelled):
            result["review"] = comparison(record, c, cancel_event=event)
        self.assertEqual(event.count, 17)
        self.assertEqual(result, {})


class ResponseRefinementTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config, cls.record = refinement_fixture()

    def test_known_real_closed_loop_refits_then_improves_only_model_counterfactual(self):
        c, record = copy.deepcopy(self.config), copy.deepcopy(self.record)
        result = refine_from_recording(record, c, offset=.3)
        self.assertEqual(result.status, "recommended", result.reason)
        self.assertAlmostEqual(result.identification.gain, 1.6, places=9)
        self.assertAlmostEqual(result.identification.tau, .3, places=9)
        self.assertAlmostEqual(result.identification.offset, .3, places=9)
        self.assertAlmostEqual(result.identification.delay, .04, places=9)
        self.assertLess(result.score_after, result.score_before)
        self.assertEqual(result.before_replay.real_y, record["y"])
        self.assertEqual(result.after_replay.real_y, record["y"])
        self.assertLess(result.before_replay.stats["output_rmse"], 1e-10)
        self.assertGreater(result.after_replay.stats["output_rmse"], 1e-3)
        self.assertTrue(any("反事实" in warning for warning in result.warnings))
        self.assertTrue(any("偏差" in warning for warning in result.warnings))
        self.assertIn("同一参考", result.explanation)

    def test_gain_change_bounds_and_deployment_controls_are_preserved(self):
        result = refine_from_recording(self.record, self.config, offset=.3)
        for key in ("kp", "ki", "kd"):
            original, changed = getattr(self.config, key), getattr(result.config, key)
            self.assertGreaterEqual(changed, .5*original)
            self.assertLessEqual(changed, 1.5*original)
            self.assertLessEqual(abs(result.changed_percent[key]), 50.+1e-10)
        for key in ("dt", "duration", "limit", "tf", "antiwindup", "noise", "disturbance", "controller"):
            self.assertEqual(getattr(result.config, key), getattr(self.config, key))
        self.assertEqual(result.config.kd, 0.)
        self.assertEqual(result.before_replay.config.gain, result.after_replay.config.gain)
        self.assertEqual(result.before_replay.t, self.record["t"])
        self.assertEqual(result.after_replay.r, self.record["r"])

    def test_candidate_prediction_matches_a_new_independent_experiment_on_updated_model(self):
        result = refine_from_recording(self.record, self.config, offset=.3, goal="fast")
        independent = recorded_loop(result.config, self.record["r"], offset=result.identification.offset,
                                    initial_y=self.record["y"][0])
        np.testing.assert_allclose(result.after_replay.model_y, independent["y"], atol=1e-10, rtol=0)
        np.testing.assert_allclose(result.after_replay.model_u, independent["u"], atol=1e-10, rtol=0)
        self.assertEqual(result.after_replay.real_u, self.record["u"])

    def test_flat_input_and_short_data_block_but_keep_useful_comparison(self):
        records = []
        flat = copy.deepcopy(self.record)
        flat["u"] = [.2]*len(flat["u"])
        records.append(flat)
        short = {key: self.record[key][:60] for key in ("t", "r", "y", "u")}
        records.append(short)
        for record in records:
            with self.subTest(length=len(record["t"])):
                result = refine_from_recording(record, self.config, offset=.3)
                self.assertEqual(result.status, "blocked")
                self.assertIsNone(result.after_replay)
                self.assertIsNone(result.score_after)
                self.assertEqual(result.tested_count, 0)
                self.assertEqual(result.before_replay.real_y, record["y"])
                self.assertEqual(asdict(result.config), asdict(self.config))

    def test_bad_validation_noise_and_unreachable_reference_do_not_produce_fake_tuning(self):
        bad = copy.deepcopy(self.record)
        rng = random.Random(3)
        bad["y"] = [y+rng.uniform(-.6, .6) for y in bad["y"]]
        unreachable = copy.deepcopy(self.record)
        unreachable["r"] = [10.]*len(unreachable["r"])
        for record in (bad, unreachable):
            result = refine_from_recording(record, self.config, offset=.3)
            self.assertEqual(result.status, "blocked", result.reason)
            self.assertIsNone(result.after_replay)
            self.assertTrue(result.reason)

    def test_too_weak_record_still_blocks_for_supported_extra_controllers(self):
        c = replace(self.config, controller="lqr")
        record = recorded_loop(c, [.5]*101)
        result = refine_from_recording(record, c)
        self.assertEqual(result.status, "blocked")
        self.assertTrue(result.reason)
        self.assertEqual(len(result.before_replay.model_y), 101)

    def test_filtered_or_mis_scaled_record_is_blocked(self):
        filtered, excess = copy.deepcopy(self.record), copy.deepcopy(self.record)
        filtered["source"]["filtered"] = True
        excess["u"][20] = self.config.limit*1.1
        for record in (filtered, excess):
            result = refine_from_recording(record, self.config, offset=.3)
            self.assertEqual(result.status, "blocked")
            self.assertEqual(result.tested_count, 0)

    def test_progress_and_cancel_at_identification_seed_and_search(self):
        for stage in ("identification", "seed", "search"):
            event, updates = threading.Event(), []
            def progress(row):
                updates.append(row)
                if row["stage"] == stage:
                    event.set()
            with self.subTest(stage=stage), self.assertRaises(SimulationCancelled):
                refine_from_recording(self.record, self.config, offset=.3, progress=progress, cancel_event=event)
            self.assertEqual(updates[-1]["stage"], stage)
        updates = []
        result = refine_from_recording(self.record, self.config, offset=.3, progress=updates.append)
        search = [row for row in updates if row["stage"] == "search"]
        self.assertEqual([row["tested"] for row in search], list(range(1, result.tested_count+1)))
        self.assertEqual(search[-1]["total"], result.tested_count)
        self.assertEqual(search[-1]["best_score"], result.score_after)
        self.assertTrue(all(b["best_score"] <= a["best_score"] for a, b in zip(search, search[1:])))

    def test_invalid_input_and_config_are_not_swallowed_as_quality_blocks(self):
        for record, c, kwargs in (({}, self.config, {}), (self.record, replace(self.config, dt=0), {}),
                                  (self.record, self.config, {"goal": "mystery"}),
                                  (self.record, self.config, {"progress": []})):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                refine_from_recording(record, c, **kwargs)

    def test_deterministic_private_finite_result_with_record_and_config_provenance(self):
        record, c = copy.deepcopy(self.record), copy.deepcopy(self.config)
        before_record, before_config = copy.deepcopy(record), asdict(c)
        result = refine_from_recording(record, c, offset=.3, goal="low_overshoot")
        repeated = refine_from_recording(record, c, offset=.3, goal="low_overshoot")
        self.assertEqual(asdict(result.config), asdict(repeated.config))
        self.assertEqual(result.score_after, repeated.score_after)
        self.assertEqual(record, before_record)
        self.assertEqual(asdict(c), before_config)
        json.dumps(asdict(result), allow_nan=False)
        self.assertEqual(result.after_replay.source, record["source"])


def multimodel_fixture(kind, controller="pid", count=360):
    c = Config(model=kind, controller=controller, gain=1.4, tau=.32, wn=4., zeta=.3,
               kp=.6, ki=.4, kd=.15, dt=.025, duration=6, delay=.025,
               cascade=kind == "position" and controller == "pid", inner_kp=1.5, inner_ki=3.,
               qy=6., qv=.7, effort=.4, horizon=8, smoothness=.1, limit=2.)
    if kind == "position":
        c.kp, c.ki, c.kd = 1., 0., 0.
    if kind == "double":
        c.kp, c.ki, c.kd = 2., 0., 2.
    rng, refs, level = random.Random(139), [], .3
    for k in range(count):
        if k >= 20 and (k-20) % 27 == 0:
            level = .3+rng.uniform(-.5, .8)
        refs.append(level)
    return c, recorded_loop(c, refs, offset=.3)


class MultiModelRefinementTests(unittest.TestCase):
    def test_four_objects_with_pid_or_cascade_use_same_type_and_independent_counterfactual(self):
        for kind in ("first", "second", "position", "double"):
            c, record = multimodel_fixture(kind)
            with self.subTest(model=kind):
                result = refine_from_recording(record, c, offset=.3)
                self.assertIn(result.status, ("recommended", "unchanged"), result.reason)
                self.assertEqual(result.identification.model_kind, kind)
                self.assertLessEqual(result.score_after, result.score_before)
                self.assertAlmostEqual(result.config.gain, 1.4, delta=.01)
                self.assertEqual(result.config.model, c.model)
                self.assertEqual(result.config.controller, c.controller)
                for key, percent in result.changed_percent.items():
                    self.assertLessEqual(abs(percent), 50.0001 if kind == "first" else 25.0001)
                    if getattr(c, key) == 0:
                        self.assertEqual(getattr(result.config, key), 0)
                if kind in ("position", "double"):
                    self.assertFalse(result.identification.stats["stable"])
                    self.assertEqual(result.after_replay.offset, .3)
                independent = recorded_loop(result.config, record["r"], offset=result.after_replay.offset,
                                            initial_y=record["y"][0])
                np.testing.assert_allclose(result.after_replay.model_y, independent["y"], atol=1e-8, rtol=0)
                self.assertEqual(result.after_replay.real_y, record["y"])

    def test_lqr_and_mpc_all_objects_preserve_n_sampling_and_limit(self):
        for controller in ("lqr", "mpc"):
            for kind in ("first", "second", "position", "double"):
                c, record = multimodel_fixture(kind, controller)
                with self.subTest(controller=controller, model=kind):
                    result = refine_from_recording(record, c, offset=.3)
                    self.assertIn(result.status, ("recommended", "unchanged"), result.reason)
                    self.assertEqual(result.identification.model_kind, kind)
                    self.assertLessEqual(result.score_after, result.score_before)
                    self.assertLessEqual(result.tested_count, 9)
                    for key in ("horizon", "dt", "limit", "tf", "kp", "ki", "kd", "cascade"):
                        self.assertEqual(getattr(result.config, key), getattr(c, key))
                    self.assertTrue(all(abs(v) <= c.limit+1e-10 for v in result.after_replay.model_u))
                    self.assertTrue(all(abs(v) <= 25.0001 for v in result.changed_percent.values()))
                    self.assertEqual(result.after_replay.real_u, record["u"])

    def test_model_mismatch_ambiguity_and_unfinished_selection_are_blocked(self):
        c, record = multimodel_fixture("position")
        from controllab.core.model_identification import identify_model
        fitted = identify_model(record["t"], record["u"], record["y"], method="auto", max_delay=3)
        for condition in ("mismatch", "ambiguous", "budget", "quality", "heldout"):
            changed = copy.deepcopy(fitted)
            if condition == "mismatch":
                changed.model_kind = "second"
            elif condition == "ambiguous":
                changed.stats["ambiguous"] = True
            elif condition == "budget":
                changed.stats["budget_exhausted"] = True
            elif condition == "quality":
                changed.transferable = False
            else:
                changed.stats["parameters_fit_on_validation"] = True
            with self.subTest(condition=condition), patch('controllab.core.response_review.identify_model', return_value=changed):
                result = refine_from_recording(record, c, offset=.3)
            self.assertEqual(result.status, "blocked")
            self.assertIsNone(result.after_replay)
            self.assertEqual(asdict(result.config), asdict(c))

    def test_mpc_work_limit_is_explicit_and_auto_identification_is_cancelable(self):
        c, record = multimodel_fixture("first", "mpc", count=1001)
        with patch('controllab.core.response_review.identify_model') as identifier:
            result = refine_from_recording(record, c, offset=.3)
        identifier.assert_not_called()
        self.assertEqual(result.status, "blocked")
        self.assertIn("1000", result.reason)
        c, record = multimodel_fixture("second", "lqr")
        class DuringIdentification:
            def __init__(self):
                self.checks = 0
                self.identification = False
            def is_set(self):
                if self.identification:
                    self.checks += 1
                return self.checks >= 10
        token = DuringIdentification()
        def progress(row):
            if row["stage"] == "identification":
                token.identification = True
        with self.assertRaises(SimulationCancelled):
            refine_from_recording(record, c, offset=.3, cancel_event=token, progress=progress)
        self.assertEqual(token.checks, 10)

    def test_local_coordinate_progress_zero_weights_and_search_cancel(self):
        c, record = multimodel_fixture("position", "lqr")
        c.qv = 0.
        updates = []
        result = refine_from_recording(record, c, offset=.3, progress=updates.append)
        self.assertIn(result.status, ("recommended", "unchanged"), result.reason)
        self.assertEqual(result.config.qv, 0.)
        self.assertEqual(result.changed_percent["qv"], 0.)
        self.assertLessEqual(result.tested_count, 5)
        search = [row for row in updates if row["stage"] == "search"]
        self.assertEqual([r["tested"] for r in search], list(range(1, result.tested_count+1)))
        event = threading.Event()
        def progress(row):
            if row["stage"] == "search" and row["tested"] == 2:
                event.set()
        with self.assertRaises(SimulationCancelled):
            refine_from_recording(record, c, offset=.3, cancel_event=event, progress=progress)


if __name__ == "__main__":
    unittest.main(verbosity=2)
