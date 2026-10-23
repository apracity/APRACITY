import tkinter as tk
import unittest
from unittest.mock import patch

from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.usage_guide import ACTION_KEYS, GuidancePanel, guidance_for


class GuideLogicTests(unittest.TestCase):
    def test_old_trace_does_not_mark_new_identification_as_applied(self):
        state = {"id_fitted": True, "id_transferable": True, "has_trace": True}
        self.assertNotEqual(guidance_for("overview", state).steps[1].state, "done")
        self.assertEqual(guidance_for("overview", dict(state, model_ready=True)).steps[1].state, "done")
        self.assertNotEqual(guidance_for("overview", dict(state, model_ready=True)).steps[2].state, "done")

    def test_current_algorithm_and_controller_change_the_actual_instructions(self):
        lowpass = guidance_for("signal", {"signal_algorithm": "lowpass"})
        kalman = guidance_for("signal", {"signal_algorithm": "kalman"})
        self.assertIn("截止频率", lowpass.steps[1].detail)
        self.assertIn("实际系数", kalman.steps[1].detail)
        for method, phrase in (("pid", "Kp"), ("lqr", "Qy"), ("mpc", "预测时长")):
            self.assertIn(phrase, guidance_for("sim", {"controller": method}).steps[1].detail)

    def test_all_topics_have_three_real_actions_and_curve_and_stop_guidance(self):
        for page in ("debug", "signal", "data", "sim", "review", "overview"):
            with self.subTest(page=page):
                guide = guidance_for(page)
                self.assertEqual(len(guide.steps), 3)
                self.assertTrue(all(step.action in ACTION_KEYS for step in guide.steps))
                self.assertTrue(guide.reading)
                self.assertTrue(guide.stopping)

    def test_data_requires_loaded_record_and_preserves_actual_input_semantics(self):
        empty = guidance_for("signal")
        self.assertTrue(empty.steps[0].enabled)
        self.assertFalse(empty.steps[1].enabled)
        self.assertEqual(empty.steps[2].action, "import_data")
        self.assertIn("实际输入 u", empty.steps[0].detail)
        loaded = guidance_for("signal", {"data_loaded": True, "has_input": True, "processed_ok": True})
        self.assertEqual(loaded.steps[0].state, "done")
        self.assertEqual(loaded.steps[1].state, "done")
        self.assertTrue(loaded.steps[2].enabled)
        self.assertEqual(loaded.steps[2].action, "send_identification")

    def test_identification_needs_actual_input_and_minimum_samples(self):
        for flags in ({"data_loaded": True, "samples": 100},
                      {"data_loaded": True, "has_input": True, "samples": 59}):
            self.assertFalse(guidance_for("data", flags).steps[1].enabled)
        ready = guidance_for("data", {"data_loaded": True, "has_input": True, "samples": 60})
        self.assertTrue(ready.steps[1].enabled)
        self.assertFalse(ready.steps[2].enabled)
        legacy = guidance_for("data", {"data_loaded": True, "has_input": True, "samples": 30,
                                       "identification_method": "arx"})
        self.assertTrue(legacy.steps[1].enabled)
        self.assertIn("30", legacy.steps[0].detail)

    def test_bad_fit_cannot_transfer_and_good_fit_can(self):
        for transferable in (False, True):
            guide = guidance_for("data", {"id_fitted": True, "id_transferable": transferable})
            self.assertEqual(guide.steps[2].enabled, transferable)
        inconsistent = guidance_for("data", {"id_fitted": False, "id_transferable": True})
        self.assertFalse(inconsistent.steps[2].enabled)

    def test_real_connection_prevents_guide_from_replacing_hardware_with_demo(self):
        guide = guidance_for("debug", {"device_connected": True, "samples": 200})
        self.assertFalse(guide.steps[1].enabled)
        self.assertTrue(guide.steps[2].enabled)
        self.assertNotIn("connect", ACTION_KEYS)
        self.assertNotIn("send_control", ACTION_KEYS)

    def test_send_capture_requires_samples_and_malformed_counts_are_not_ready(self):
        for count in (None, "bad", -1, 4):
            self.assertFalse(guidance_for("debug", {"samples": count}).steps[2].enabled)
        self.assertTrue(guidance_for("debug", {"samples": 5}).steps[2].enabled)

    def test_context_is_read_only_and_unknown_page_is_actionable_error(self):
        state = {"data_loaded": True, "has_input": True}
        previous = dict(state)
        guidance_for("data", state)
        self.assertEqual(state, previous)
        with self.assertRaises(ValueError):
            guidance_for("unknown", state)

    def test_five_stage_order_and_closed_loop_are_explicit(self):
        stages = [value for value in GuidancePanel.TOPICS.values() if value not in (None, "overview")]
        self.assertEqual(stages, ["debug", "signal", "data", "sim", "review"])
        for number, page in enumerate(stages, start=1):
            self.assertIn(f"第 {number} 步", guidance_for(page).reading)
        overview = guidance_for("overview")
        self.assertIn("1 采集 → 2 处理 → 3 辨识选型 → 4 仿真应用 → 5 实测复盘 → 回到 1", overview.reading)
        self.assertEqual(overview.steps[0].action, "open_devices")
        self.assertEqual(overview.steps[-1].action, "open_review")
        self.assertEqual(guidance_for("debug").steps[-1].button, "送入第 2 步")

    def test_review_requires_record_and_registered_device_config(self):
        empty = guidance_for("review")
        self.assertEqual([step.action for step in empty.steps], ["open_review", "register_deployed", "compare_recording"])
        self.assertTrue(empty.steps[0].enabled)
        self.assertTrue(empty.steps[1].enabled)
        self.assertFalse(empty.steps[2].enabled)
        for partial in ({"review_loaded": True}, {"device_config_registered": True},
                        {"review_loaded": True, "device_config_registered": True, "device_config_confirmed": False}):
            self.assertFalse(guidance_for("review", partial).steps[2].enabled)
        ready = {"review_loaded": True, "device_config_registered": True, "device_config_confirmed": True}
        self.assertTrue(guidance_for("review", ready).steps[2].enabled)
        self.assertEqual(guidance_for("review", dict(ready, review_compared=True)).steps[2].state, "done")

    def test_review_completion_does_not_claim_full_loop_without_matching_context(self):
        self.assertNotEqual(guidance_for("overview", {"review_compared": True}).steps[-1].state, "done")
        complete = {"review_loaded": True, "device_config_registered": True, "review_compared": True}
        self.assertEqual(guidance_for("overview", complete).steps[-1].state, "done")
        self.assertIn("登记不等于下发", guidance_for("review").steps[1].detail)
        self.assertIn("不自动写入设备", guidance_for("review").stopping)

    def test_simulation_has_an_actual_entry_to_review_without_claiming_device_success(self):
        guide = guidance_for("sim", {"has_trace": True})
        self.assertEqual(guide.steps[2].action, "open_review")
        self.assertTrue(guide.steps[2].enabled)
        self.assertNotEqual(guide.steps[2].state, "done")


class GuidancePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.root = tk.Tk()
        cls.root.withdraw()
        apply_styles(cls.root, "Microsoft YaHei UI")

    @classmethod
    def tearDownClass(cls):
        cls.root.destroy()

    def setUp(self):
        self.actions = []
        self.panel = GuidancePanel(self.root, PALETTE, "Microsoft YaHei UI", self.actions.append)
        self.panel.pack(fill="x")
        self.root.update_idletasks()

    def tearDown(self):
        self.panel.destroy()

    def test_collapsed_is_header_only_and_expansion_is_retained_across_context_updates(self):
        self.assertFalse(self.panel.expanded)
        self.assertEqual(self.panel.body.winfo_manager(), "")
        self.panel.set_expanded(True)
        self.assertEqual(self.panel.body.winfo_manager(), "pack")
        self.panel.update_context("data", {"samples": 100})
        self.assertTrue(self.panel.expanded)
        self.panel.toggle()
        self.assertEqual(self.panel.body.winfo_manager(), "")

    def test_polling_does_not_rebuild_widgets_or_invoke_actions(self):
        widget_ids = [str(w["button"]) for w in self.panel.step_widgets]
        with patch("tkinter.Toplevel", wraps=tk.Toplevel) as windows:
            for _ in range(25):
                self.assertFalse(self.panel.update_context("signal", {}))
        self.assertEqual(windows.call_count, 0)
        self.assertEqual([str(w["button"]) for w in self.panel.step_widgets], widget_ids)
        self.assertEqual(self.actions, [])

    def test_disabled_steps_do_not_dispatch_and_enabled_step_matches_real_action(self):
        self.panel.invoke_step(1)
        self.assertEqual(self.actions, [])
        self.panel.invoke_step(0)
        self.assertEqual(self.actions, ["import_data"])
        self.panel.update_context("data", {"data_loaded": True, "has_input": True, "samples": 100})
        self.panel.invoke_step(1)
        self.assertEqual(self.actions[-1], "fit_model")
        self.panel.invoke_step(2)
        self.assertNotIn("transfer_model", self.actions)

    def test_manual_overview_survives_page_state_polling(self):
        self.panel.overview()
        self.assertEqual(self.panel.content.title, "完整调试流程")
        self.panel.update_context("debug", {"samples": 100})
        self.assertEqual(self.panel.content.title, "完整调试流程")
        self.panel.topic.set("跟随当前页面")
        self.panel.update_context("sim", {"has_trace": True})
        self.assertEqual(self.panel.content.title, "控制调试")

    def test_example_is_explicit_and_no_automatic_hardware_action_exists(self):
        self.assertEqual(self.actions, [])
        self.panel.example_button.invoke()
        self.assertEqual(self.actions, ["run_guided_example"])
        with self.assertRaises(ValueError):
            self.panel.dispatch("connect")

    def test_review_topic_dispatches_only_enabled_real_actions_inline(self):
        self.panel.overview("review")
        self.assertEqual(self.panel.content.title, "实测复盘")
        self.panel.invoke_step(2)
        self.assertEqual(self.actions, [])
        self.panel.update_context("review", {"review_loaded": True, "device_config_registered": True,
                                             "device_config_confirmed": True})
        with patch("tkinter.Toplevel", side_effect=AssertionError("unexpected window")):
            self.panel.invoke_step(0)
            self.panel.invoke_step(1)
            self.panel.invoke_step(2)
        self.assertEqual(self.actions, ["open_review", "register_deployed", "compare_recording"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
