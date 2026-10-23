import copy
import json
import math
import threading
import unittest
from dataclasses import asdict, replace
from unittest.mock import patch

from controllab.core.auto_tuning import GOALS, recommend_controller, score_trace
from controllab.core.control_core import Config, SimulationCancelled, Trace, simulate
from controllab.core.model_identification import identify_model


def known_identification(gain=1.4, tau=.3, delay=3, offset=.2):
    """独立连续一阶 ZOH 生成器，包含足够训练与验证输入变化。"""
    import random
    rng = random.Random(179)
    count, dt = 480, .02
    u, level = [], 0.
    for k in range(count):
        if k % 13 == 0:
            level = rng.uniform(-1.0, 1.5)
        u.append(level)
    t = [k*dt for k in range(count)]
    y, decay = [offset+gain*u[0]], math.exp(-dt/tau)
    for k in range(count-1):
        equilibrium = gain*u[max(0, k-delay)]+offset
        y.append(equilibrium+(y[-1]-equilibrium)*decay)
    return identify_model(t, u, y, max_delay=8)


def config(**changes):
    return replace(Config(kp=.1, ki=0, kd=0, dt=.02, duration=3, target=1, limit=3), **changes)


class AutoTuningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.identification = known_identification()

    def test_known_plant_improves_model_tracking_without_claiming_global_optimum(self):
        result = recommend_controller(self.identification, config())
        self.assertLess(result.after_score, result.before_score*.5)
        self.assertLess(result.after_stats["normalized_tail_rms"], .02)
        self.assertLess(result.after_stats["normalized_iae"], result.before_stats["normalized_iae"])
        self.assertEqual(result.goal, "balanced")
        self.assertIn("有限", result.explanation)
        self.assertTrue(any("不代表全局最优" in warning for warning in result.warnings))
        self.assertTrue(any("新采集数据" in warning for warning in result.warnings))
        self.assertGreater(result.tested_count, 10)
        self.assertLessEqual(result.tested_count, 91)

    def test_original_sampling_limit_target_and_duration_are_preserved(self):
        base = config(dt=.03, duration=3.9, target=.7, limit=1.3)
        result = recommend_controller(self.identification, base)
        for name in ("dt", "duration", "target", "limit"):
            self.assertEqual(getattr(result.config, name), getattr(base, name))
        self.assertAlmostEqual(result.config.gain, self.identification.gain)
        self.assertAlmostEqual(result.config.tau, self.identification.tau)
        self.assertAlmostEqual(result.config.delay, self.identification.delay)
        self.assertEqual(len(result.recommended.t), math.floor(base.duration/base.dt+1e-9)+1)
        self.assertAlmostEqual(result.recommended.t[1], base.dt)
        self.assertTrue(all(abs(u) <= base.limit for u in result.recommended.u))
        self.assertTrue(any("采样周期与辨识记录不同" in warning for warning in result.warnings))

    def test_fractional_delay_is_evaluated_by_the_existing_full_simulator(self):
        identification = copy.deepcopy(self.identification)
        identification.delay = .035
        result = recommend_controller(identification, config())
        self.assertEqual(result.config.delay, .035)
        replay = simulate(result.config)
        self.assertEqual(asdict(replay), asdict(result.recommended))
        self.assertEqual(result.recommended.y[1], 0)
        self.assertGreater(result.recommended.y[2], 0)

    def test_unreachable_target_is_rejected_before_search(self):
        with patch('controllab.core.auto_tuning.simulate') as simulator:
            with self.assertRaisesRegex(ValueError, "目标超出当前输出限幅"):
                recommend_controller(self.identification, config(target=.7, limit=.4))
        simulator.assert_not_called()

    def test_near_saturation_goal_remains_bounded_and_warns_about_headroom(self):
        result = recommend_controller(self.identification, config(target=.54, limit=.4))
        self.assertTrue(all(abs(u) <= .4 for u in result.recommended.u))
        self.assertTrue(any("接近执行范围边界" in warning for warning in result.warnings))

    def test_negative_increment_step_is_supported(self):
        result = recommend_controller(self.identification, config(target=-.7, limit=1.0))
        self.assertEqual(result.config.target, -.7)
        self.assertLessEqual(result.after_score, result.before_score)
        self.assertLess(abs(result.recommended.y[-1]+.7), .03)

    def test_objective_goals_express_a_real_speed_overshoot_tradeoff(self):
        t = [i*.05 for i in range(21)]
        def interpolate(knots):
            result = []
            for i in range(21):
                segment = min(3, i//5)
                fraction = (i-segment*5)/5
                result.append(knots[segment]*(1-fraction)+knots[segment+1]*fraction)
            return result
        fast_y = interpolate([0, .8, 1.3, 1.1, 1])
        slow_y = interpolate([0, .3, .6, .9, 1])
        fast_trace = Trace(t, [1]*21, fast_y, [1]*21, fast_y, [0]*21)
        slow_trace = Trace(t, [1]*21, slow_y, [1]*21, slow_y, [0]*21)
        base = config(dt=.05, duration=1)
        self.assertLess(score_trace(fast_trace, base, "fast")[0], score_trace(slow_trace, base, "fast")[0])
        self.assertGreater(score_trace(fast_trace, base, "low_overshoot")[0], score_trace(slow_trace, base, "low_overshoot")[0])

    def test_dimensionless_score_is_invariant_to_output_unit_conversion(self):
        base = config()
        trace = simulate(base)
        score, _ = score_trace(trace, base)
        scaled = Trace(trace.t[:], [10*v for v in trace.r], [10*v for v in trace.y], trace.u[:],
                       [10*v for v in trace.measured], [10*v for v in trace.rate])
        scaled_base = replace(base, gain=base.gain*10, target=base.target*10)
        self.assertAlmostEqual(score, score_trace(scaled, scaled_base)[0], places=12)

    def test_all_goal_options_return_finite_serializable_scores(self):
        for goal in GOALS:
            with self.subTest(goal=goal):
                result = recommend_controller(self.identification, config(), goal=goal)
                self.assertTrue(math.isfinite(result.after_score))
                self.assertLessEqual(result.after_score, result.before_score+1e-12)
                json.dumps(asdict(result), ensure_ascii=False, allow_nan=False)

    def test_quality_gates_reject_unsupported_or_unvalidated_data(self):
        modifications = [lambda r: r.stats.update(method="step"),
                         lambda r: r.stats.update(uniform_sampling=False),
                         lambda r: r.stats.update(validation_input_excited=False),
                         lambda r: r.stats.update(parameters_fit_on_validation=True),
                         lambda r: r.stats.update(validation_normalized_rmse=.8),
                         lambda r: r.stats.update(validation_r2=.1),
                         lambda r: r.stats.update(condition_number=1e7),
                         lambda r: setattr(r, "transferable", False),
                         lambda r: setattr(r, "gain", -1),
                         lambda r: setattr(r, "tau", float("nan"))]
        for modify in modifications:
            identification = copy.deepcopy(self.identification)
            modify(identification)
            with self.subTest(modification=modify), self.assertRaises(ValueError):
                recommend_controller(identification, config())

    def test_bad_goal_zero_target_non_pid_and_non_callable_progress_are_rejected(self):
        for kwargs, base in (({"goal": "unknown"}, config()), ({}, config(target=0)),
                             ({}, config(controller="lqr")), ({"progress": []}, config())):
            with self.subTest(kwargs=kwargs, base=base), self.assertRaises(ValueError):
                recommend_controller(self.identification, base, **kwargs)

    def test_pre_cancel_does_not_evaluate_or_publish_any_candidate(self):
        event = threading.Event()
        event.set()
        updates = []
        with patch('controllab.core.auto_tuning.simulate') as simulator:
            with self.assertRaises(SimulationCancelled):
                recommend_controller(self.identification, config(), cancel_event=event, progress=updates.append)
        self.assertEqual(updates, [])
        simulator.assert_not_called()

    def test_progress_can_cooperatively_cancel_between_candidates(self):
        event, updates = threading.Event(), []
        def progress(update):
            updates.append(update)
            if update["tested"] == 3:
                event.set()
        results = {}
        with self.assertRaises(SimulationCancelled):
            results["recommendation"] = recommend_controller(self.identification, config(), cancel_event=event, progress=progress)
        self.assertEqual([update["tested"] for update in updates], [1, 2, 3])
        self.assertEqual(results, {})
        self.assertEqual(len({update["total"] for update in updates}), 1)

    def test_cancel_token_reaches_the_inner_simulation_before_first_candidate_finishes(self):
        class CancelAfterChecks:
            def __init__(self):
                self.checks = 0
            def is_set(self):
                self.checks += 1
                return self.checks >= 20
        event, updates = CancelAfterChecks(), []
        with self.assertRaises(SimulationCancelled):
            recommend_controller(self.identification, config(), cancel_event=event, progress=updates.append)
        self.assertEqual(event.checks, 20)
        self.assertEqual(updates, [])

    def test_completed_progress_counts_attempts_and_best_score_never_worsens(self):
        updates = []
        result = recommend_controller(self.identification, config(), progress=updates.append)
        self.assertEqual([row["tested"] for row in updates], list(range(1, result.tested_count+1)))
        self.assertEqual(updates[-1]["total"], result.tested_count)
        self.assertEqual(updates[-1]["best_score"], result.after_score)
        self.assertTrue(all(b["best_score"] <= a["best_score"]+1e-12 for a, b in zip(updates, updates[1:])))

    def test_long_record_reduces_candidates_without_changing_sampling(self):
        event, updates, lengths = threading.Event(), [], []
        original = simulate
        def capture_trace(*args, **kwargs):
            trace = original(*args, **kwargs)
            lengths.append(len(trace.t))
            return trace
        def stop_after_baseline(update):
            updates.append(update)
            event.set()
        with patch('controllab.core.auto_tuning.simulate', side_effect=capture_trace):
            with self.assertRaises(SimulationCancelled):
                recommend_controller(self.identification, config(duration=120), cancel_event=event, progress=stop_after_baseline)
        self.assertEqual(lengths, [6001])
        self.assertLessEqual(updates[0]["total"], 31)

    def test_unsuitable_candidate_is_skipped_without_losing_the_search(self):
        calls, original = [], simulate
        def one_failure(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise ValueError("注入的一组不可评价参数")
            return original(*args, **kwargs)
        with patch('controllab.core.auto_tuning.simulate', side_effect=one_failure):
            result = recommend_controller(self.identification, config())
        self.assertEqual(result.failed_count, 1)
        self.assertGreater(result.tested_count, 2)
        self.assertTrue(math.isfinite(result.after_score))

    def test_unavailable_baseline_uses_none_rather_than_nonfinite_json_score(self):
        count, original = [0], simulate
        def baseline_failure(*args, **kwargs):
            count[0] += 1
            if count[0] == 1:
                raise ValueError("原参数无法生成响应")
            return original(*args, **kwargs)
        with patch('controllab.core.auto_tuning.simulate', side_effect=baseline_failure):
            result = recommend_controller(self.identification, config())
        self.assertIsNone(result.baseline)
        self.assertIsNone(result.before_score)
        self.assertFalse(result.before_stats["valid"])
        json.dumps(asdict(result), ensure_ascii=False, allow_nan=False)

    def test_search_is_deterministic_and_does_not_mutate_inputs(self):
        base, identification = config(), copy.deepcopy(self.identification)
        original_config, original_model = asdict(base), asdict(identification)
        first = recommend_controller(identification, base)
        second = recommend_controller(identification, base)
        self.assertEqual(asdict(first.config), asdict(second.config))
        self.assertEqual(first.after_score, second.after_score)
        self.assertEqual(asdict(first.recommended), asdict(second.recommended))
        self.assertEqual(asdict(base), original_config)
        self.assertEqual(asdict(identification), original_model)


if __name__ == "__main__":
    unittest.main(verbosity=2)
