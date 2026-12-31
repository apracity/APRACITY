"""Sidebar navigation retains cached page geometry, data and widget state."""

import copy
import math
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from controllab.app import App
from controllab.core.data_analysis import ALGORITHMS


class PageNavigationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patches = ExitStack()
        directory = cls.patches.enter_context(tempfile.TemporaryDirectory())
        cls.patches.enter_context(patch("controllab.app.data_dir", return_value=Path(directory)))
        cls.patches.enter_context(patch("controllab.ui.debug_ui.list_ports", return_value=[]))
        cls.hardware = cls.patches.enter_context(patch("controllab.ui.debug_ui.SerialReceiver",
            side_effect=AssertionError("Navigation tests must not access physical serial ports")))
        cls.patches.enter_context(patch.object(App, "reveal", lambda app: app.withdraw()))
        cls.patches.enter_context(patch.object(App, "load_step_preferences", return_value=False))
        cls.app, cls.errors = App(), []
        cls.initial_page = cls.app.current_page
        cls.app.report_callback_exception = lambda kind, value, trace: cls.errors.append(
            f"{kind.__name__}: {value}")
        cls.app.after_cancel(cls.app._startup_id)
        cls.app._startup_id = None
        cls.app.auto.set(False)
        cls.app.signal_lab.auto.set(False)
        cls.app.update()

    @classmethod
    def tearDownClass(cls):
        app = cls.app
        app._closed = True
        app.cancel_simulation()
        for name in ("pending", "_startup_id", "_sim_poll_id", "_usage_poll_id"):
            pending = getattr(app, name, None)
            if pending is not None:
                app.after_cancel(pending)
        for panel in (app.tuning_panel, app.review_panel, app.frequency_panel,
                      app.capture_health, app.review_health, app.signal_lab,
                      app.identification, app.debug_panel):
            panel.shutdown()
        app.destroy()
        cls.patches.close()
        if cls.errors:
            raise AssertionError(cls.errors)

    def setUp(self):
        self.app.show_page("debug")

    def tearDown(self):
        self.assertEqual(self.app.state(), "withdrawn")
        self.assertEqual(self.errors, [])
        self.hardware.assert_not_called()

    def assert_cached_pages(self, key):
        app = self.app
        self.assertEqual(app.current_page, key)
        self.assertEqual(app.host.pages, app.pages)
        self.assertTrue(all(page.winfo_exists() for page in app.pages.values()))
        if app.host._size is not None:
            self.assertEqual(app.pages[key].winfo_manager(), "place")

    def test_initial_debug_and_each_transition_retain_all_cached_pages(self):
        self.assertEqual(self.initial_page, "debug")
        original_pages = dict(self.app.pages)
        for _ in range(2):
            for key in self.app.pages:
                self.app.show_page(key)
                self.assert_cached_pages(key)
                self.app.update()
                self.assert_cached_pages(key)
        self.assertEqual(self.app.pages, original_pages)
        self.assertTrue(all(page.winfo_exists() for page in original_pages.values()))

    def test_parameters_selected_tabs_and_imported_data_survive_round_trip(self):
        app, lab = self.app, self.app.signal_lab
        app.variables["kp"].set("7.125")
        app.field_steps["kp"].set("0.025")
        debug_tab = app.debug_panel.notebook.tabs()[1]
        review_tab = app.review_panel.notebook.tabs()[2]
        app.debug_panel.notebook.select(debug_tab)
        app.review_panel.notebook.select(review_tab)
        lab.algorithm.set(ALGORITHMS["raw"])
        times = [i * .01 for i in range(64)]
        values = [math.sin(i * .2) for i in range(64)]
        self.assertTrue(lab.set_data(times, values, name="Navigation retention fixture",
                                     u=[.25] * 64, r=[1.] * 64))
        dataset, result = lab.dataset, lab.result
        before_data = copy.deepcopy(dataset)
        before_series = copy.deepcopy(lab.time_plot.series)
        for key in ("signal", "data", "sim", "review", "help", "debug", "signal", "debug"):
            app.show_page(key)
            app.update()
            self.assert_cached_pages(key)
        self.assertEqual(app.variables["kp"].get(), "7.125")
        self.assertEqual(app.field_steps["kp"].get(), "0.025")
        self.assertEqual(app.debug_panel.notebook.select(), debug_tab)
        self.assertEqual(app.review_panel.notebook.select(), review_tab)
        self.assertIs(lab.dataset, dataset)
        self.assertIs(lab.result, result)
        self.assertEqual(lab.dataset, before_data)
        self.assertEqual(lab.time_plot.series, before_series)

    def test_reselecting_current_page_does_not_touch_layout_or_header(self):
        app = self.app
        app.show_page("signal")
        with ExitStack() as stack:
            calls = []
            for page in app.pages.values():
                for name in ("place", "place_forget", "tkraise"):
                    calls.append(stack.enter_context(patch.object(page, name, wraps=getattr(page, name))))
            for widget in (*app.nav_buttons.values(), app.page_title,
                           app.page_subtitle, app.page_kicker):
                calls.append(stack.enter_context(patch.object(widget, "configure", wraps=widget.configure)))
            for _ in range(4):
                app.show_page("signal")
                self.assertEqual(app.current_page, "signal")
            for call in calls:
                call.assert_not_called()
        self.assert_cached_pages("signal")

    def test_header_and_two_nav_buttons_change_before_cached_page_raise(self):
        app, actions = self.app, []
        app.show_page("signal")
        app.show_page("debug")

        def record(widget, method, label):
            original = getattr(widget, method)
            def invoke(*args, **kwargs):
                actions.append(label)
                return original(*args, **kwargs)
            return patch.object(widget, method, side_effect=invoke)

        with ExitStack() as stack:
            for widget, label in ((app.page_title, "title"), (app.page_subtitle, "subtitle"),
                                  (app.page_kicker, "kicker")):
                stack.enter_context(record(widget, "configure", label))
            for key, button in app.nav_buttons.items():
                stack.enter_context(record(button, "configure", "nav_" + key))
            stack.enter_context(record(app.pages["signal"], "place", "map_signal"))
            stack.enter_context(record(app.pages["signal"], "tkraise", "raise_signal"))
            stack.enter_context(record(app.pages["debug"], "place_forget", "unmap_debug"))
            app.show_page("signal")
        self.assertEqual(actions, ["nav_debug", "nav_signal", "title", "subtitle", "raise_signal"])
        self.assert_cached_pages("signal")


if __name__ == "__main__":
    unittest.main()


class AppLifecycleTests(unittest.TestCase):
    def test_destroy_before_first_idle_cancels_owned_callbacks(self):
        with tempfile.TemporaryDirectory() as directory, ExitStack() as patches:
            patches.enter_context(patch("controllab.app.data_dir", return_value=Path(directory)))
            patches.enter_context(patch("controllab.ui.debug_ui.list_ports", return_value=[]))
            patches.enter_context(patch.object(App, "load_step_preferences", return_value=False))
            app = App()
            errors = []
            app.tk.createcommand("capture_lifecycle_bgerror", errors.append)
            app.tk.eval("proc bgerror {message} {capture_lifecycle_bgerror $message}")
            try:
                app.destroy()
                app.destroy()
                app.tk.call("update")
                self.assertEqual(errors, [])
                self.assertEqual(app.tk.call("after", "info"), "")
                self.assertFalse((Path(directory) / "session.json").exists())
            finally:
                app.tk.deletecommand("capture_lifecycle_bgerror")
