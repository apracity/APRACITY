"""Idempotent responsive layouts, using real widgets in a withdrawn Tk root."""

import tkinter as tk
import unittest
from contextlib import ExitStack
from tkinter import ttk
from types import SimpleNamespace
from unittest.mock import patch

from controllab.app import App
from controllab.core.control_core import Config
from controllab.ui.debug_ui import DebugPanel
from controllab.ui.design_theme import PALETTE, apply_styles
from controllab.ui.frequency_ui import FrequencyPanel
from controllab.ui.health_ui import HealthPanel
from controllab.ui.plot_widget import Plot
from controllab.ui.review_ui import ReviewPanel
from controllab.ui.usage_guide import GuidancePanel


FONT = "Microsoft YaHei UI"


class ResponsiveLayoutTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        apply_styles(self.root, FONT)
        self.status = tk.StringVar(self.root)
        self.panels, self.errors = [], []
        self.root.report_callback_exception = lambda kind, value, trace: self.errors.append(
            f"{kind.__name__}: {value}")

    def tearDown(self):
        self.assertEqual(self.root.state(), "withdrawn")
        for panel in self.panels:
            panel.shutdown()
        self.root.update_idletasks()
        for child in tuple(self.root.winfo_children()):
            child.destroy()
        self.root.update_idletasks()
        self.root.destroy()
        self.assertEqual(self.errors, [])

    @staticmethod
    def event(panel, width=1000, height=600):
        return SimpleNamespace(widget=panel, width=width, height=height)

    def test_health_only_changes_width_and_compact_dependent_options(self):
        panel = HealthPanel(self.root, Plot, PALETTE, FONT, self.status,
                            {"fixture": lambda: None}, Config, lambda: None,
                            lambda: None, lambda: None)
        self.panels.append(panel)
        panel.resize_layout(self.event(panel))
        with patch.object(panel.note_label, "configure", wraps=panel.note_label.configure) as note, \
             patch.object(panel.source_label, "configure", wraps=panel.source_label.configure) as source, \
             patch.object(panel.detail_text, "configure", wraps=panel.detail_text.configure) as detail, \
             patch.object(panel.source_label, "pack", wraps=panel.source_label.pack) as show, \
             patch.object(panel.source_label, "pack_forget", wraps=panel.source_label.pack_forget) as hide:
            for height in (600, 620, 610):
                panel.resize_layout(self.event(panel, height=height))
            for call in (note, source, detail, show, hide):
                call.assert_not_called()
            panel.resize_layout(self.event(panel, width=1200))
            self.assertEqual((note.call_count, source.call_count), (1, 1))
            detail.assert_not_called()
            panel.resize_layout(self.event(panel, width=1200, height=490))
            panel.resize_layout(self.event(panel, width=1200, height=450))
            self.assertEqual((hide.call_count, detail.call_count), (1, 1))
            self.assertEqual(panel.source_label.winfo_manager(), "")
            self.assertEqual(int(panel.detail_text.cget("height")), 4)
            panel.resize_layout(self.event(panel, width=1200, height=500))
            panel.resize_layout(self.event(panel, width=1200, height=600))
            self.assertEqual((show.call_count, detail.call_count), (1, 2))
            self.assertEqual((note.call_count, source.call_count), (1, 1))
            self.assertEqual(panel.source_label.winfo_manager(), "pack")
            self.assertEqual(int(panel.detail_text.cget("height")), 6)
            self.assertEqual(int(panel.note_label.cget("wraplength")), 1190)
            self.assertEqual(int(panel.source_label.cget("wraplength")), 1176)

    def test_frequency_repeated_height_changes_do_not_repack_or_rewrap(self):
        panel = FrequencyPanel(self.root, None, PALETTE, FONT, self.status, Config, lambda: None)
        self.panels.append(panel)
        panel._resize(self.event(panel))
        with patch.object(panel.progress_label, "configure", wraps=panel.progress_label.configure) as progress, \
             patch.object(panel.note_label, "configure", wraps=panel.note_label.configure) as note, \
             patch.object(panel.note_label, "pack", wraps=panel.note_label.pack) as show, \
             patch.object(panel.note_label, "pack_forget", wraps=panel.note_label.pack_forget) as hide:
            for height in (600, 620, 610):
                panel._resize(self.event(panel, height=height))
            for call in (progress, note, show, hide):
                call.assert_not_called()
            panel._resize(self.event(panel, width=1200))
            self.assertEqual((progress.call_count, note.call_count), (1, 1))
            panel._resize(self.event(panel, width=1200, height=500))
            panel._resize(self.event(panel, width=1200, height=520))
            self.assertEqual(hide.call_count, 1)
            self.assertEqual(panel.note_label.winfo_manager(), "")
            panel._resize(self.event(panel, width=1200, height=550))
            panel._resize(self.event(panel, width=1200, height=600))
            self.assertEqual(show.call_count, 1)
            self.assertEqual((progress.call_count, note.call_count), (1, 1))
            self.assertEqual(panel.note_label.winfo_manager(), "pack")
            self.assertEqual(int(panel.note_label.cget("wraplength")), 1182)

    def test_guidance_only_rewraps_on_its_own_width_change(self):
        panel = GuidancePanel(self.root, PALETTE, FONT, lambda action: None)
        panel._resize(self.event(panel))
        with ExitStack() as stack:
            calls = [stack.enter_context(patch.object(widget, "configure", wraps=widget.configure))
                     for widget in [*(row["detail"] for row in panel.step_widgets), panel.interpretation]]
            for height in (600, 400, 600):
                panel._resize(self.event(panel, height=height))
            panel._resize(self.event(panel.body, width=1200))
            for call in calls:
                call.assert_not_called()
            panel._resize(self.event(panel, width=1200))
            panel._resize(self.event(panel, width=1200, height=400))
            self.assertTrue(all(call.call_count == 1 for call in calls))
            self.assertEqual([int(row["detail"].cget("wraplength")) for row in panel.step_widgets], [380] * 3)
            self.assertEqual(int(panel.interpretation.cget("wraplength")), 1176)

    def check_tab_layout(self, panel, normal_widgets, compact_widget, app=None):
        health = ttk.Frame(panel.notebook)
        panel.notebook.add(health, text="Health fixture")
        panel.health_tab = health
        panel.notebook.select(0)
        panel.toggle_health_layout()
        if app is not None:
            app.capture_health_page = health
            App.toggle_debug_intake(app)
        self.root.update()
        with ExitStack() as stack:
            shows, hides = [], []
            widgets = [*normal_widgets, compact_widget]
            if app is not None:
                widgets.append(app.debug_intake)
            for widget in widgets:
                shows.append(stack.enter_context(patch.object(widget, "pack", wraps=widget.pack)))
                hides.append(stack.enter_context(patch.object(widget, "pack_forget", wraps=widget.pack_forget)))
            for _ in range(3):
                panel.toggle_health_layout()
                if app is not None:
                    App.toggle_debug_intake(app)
            for call in (*shows, *hides):
                call.assert_not_called()
            panel.notebook.select(health)
            for _ in range(3):
                panel.toggle_health_layout()
                if app is not None:
                    App.toggle_debug_intake(app)
            self.root.update()
            self.assertTrue(all(widget.winfo_manager() == "" for widget in normal_widgets))
            self.assertEqual(compact_widget.winfo_manager(), "pack")
            if app is not None:
                self.assertEqual(app.debug_intake.winfo_manager(), "")
            panel.notebook.select(0)
            for _ in range(3):
                panel.toggle_health_layout()
                if app is not None:
                    App.toggle_debug_intake(app)
            # Moving among ordinary tabs does not change compact state.
            panel.notebook.select(1)
            panel.toggle_health_layout()
            if app is not None:
                App.toggle_debug_intake(app)
            self.root.update()
            self.assertTrue(all(widget.winfo_manager() == "pack" for widget in normal_widgets))
            self.assertEqual(compact_widget.winfo_manager(), "")
            self.assertTrue(all(call.call_count == 1 for call in (*shows, *hides)))
            if app is not None:
                self.assertEqual(app.debug_intake.winfo_manager(), "pack")

    def test_debug_tab_changes_and_app_intake_only_repack_on_compact_transition(self):
        intake = ttk.Frame(self.root)
        intake.pack(fill="x")
        with patch("controllab.ui.debug_ui.list_ports", return_value=[]), \
             patch("controllab.ui.debug_ui.SerialReceiver", side_effect=AssertionError("No physical ports")):
            panel = DebugPanel(self.root, Plot, PALETTE, FONT, self.status, lambda *args: None)
        panel.pack(fill="both", expand=True)
        self.panels.append(panel)
        app = SimpleNamespace(debug_panel=panel, debug_intake=intake)
        self.check_tab_layout(panel, [panel.connection_toolbar, panel.capture_stats_label],
                              panel.compact_connection, app)

    def test_review_tab_changes_only_repack_on_compact_transition(self):
        panel = ReviewPanel(self.root, Plot, PALETTE, FONT, self.status, lambda: None,
                            lambda: None, lambda: None, lambda: None, lambda *args: None)
        self.panels.append(panel)
        self.check_tab_layout(panel, [panel.setup_panel, panel.action_panel,
                                     panel.progress_label, panel.note_label], panel.compact_context)


if __name__ == "__main__":
    unittest.main()
