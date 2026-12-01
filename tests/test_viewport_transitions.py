"""Verify visual transitions preserve the latest navigation and cached panes."""

import sys
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from controllab.ui import page_viewport
from controllab.ui.page_viewport import WorkspaceViewport


class WorkspaceTransitionTests(unittest.TestCase):
    def setUp(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as error:
            self.skipTest(str(error))
        self.root.geometry("660x440")
        rail = tk.Frame(self.root, width=155)
        rail.pack(side="left", fill="y")
        self.view = WorkspaceViewport(self.root, ("first", "second", "third"))
        self.view.pack(fill="both", expand=True)
        self.view.show("first")
        self.root.update()
        self.addCleanup(self.root.destroy)

    def pump(self, condition):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            self.root.update()
            if condition():
                return
            time.sleep(.003)
        self.fail("Workspace transition did not settle")

    def test_latest_navigation_runs_with_visible_feedback(self):
        visited = []
        def go(key):
            visited.append(key)
            self.view.show(key)
        paints = []
        native_paint = page_viewport.paint_window

        def record_ready(window):
            native_paint(window)
            paints.append(self.view.loading.visible)

        start = time.monotonic()
        with patch.object(page_viewport, "paint_window", record_ready):
            self.view.navigate("第二页", lambda: go("second"))
            self.view.navigate("第三页", lambda: go("third"))
            self.assertTrue(self.view.loading.visible)
            self.assertIn("第三页", self.view.loading.message.cget("text"))
            self.pump(lambda: not self.view.busy)
        self.assertGreaterEqual(time.monotonic() - start, self.view.loading.minimum_seconds)
        self.assertEqual(paints, [True])
        self.assertEqual(visited, ["third"])
        self.assertFalse(self.view.loading.visible)
        self.assertEqual(set(self.view.pages), {"first", "second", "third"})

    @unittest.skipUnless(sys.platform == "win32", "Windows maximize and restore")
    def test_maximize_only_allocates_active_pane_then_recaches_on_switch(self):
        page = self.view.pages["second"]
        text = tk.StringVar(self.root, value="retained")
        tk.Entry(page, textvariable=text).pack()
        self.view.show("second")
        self.root.update()
        self.view.show("first")
        old_size = self.view._allocated["second"]
        covers = []
        def mapped(event):
            if event.widget is self.view.loading:
                covers.append((event.widget.winfo_width(), event.widget.winfo_height()))
        self.view.loading.bind("<Map>", mapped, add="+")
        self.root.state("zoomed")
        self.pump(lambda: bool(covers) and not self.view.busy)
        self.assertEqual(covers, [(self.root.winfo_width(), self.root.winfo_height())])
        self.assertEqual(page.winfo_manager(), "")
        self.assertEqual(self.view._allocated["second"], old_size)
        self.assertEqual(self.view._allocated["first"], self.view._size)
        self.root.state("normal")
        self.pump(lambda: len(covers) == 2 and not self.view.busy)
        self.view.show("second")
        self.root.update()
        self.assertTrue(page.winfo_ismapped())
        self.assertEqual(self.view._allocated["second"], self.view._size)
        self.assertEqual(text.get(), "retained")

    def test_cover_follows_manual_window_resize_including_sidebar(self):
        self.root.geometry("900x590+28+44")
        self.pump(lambda: self.view.loading.winfo_viewable()
                  and self.view.loading.winfo_width() == self.root.winfo_width())
        self.assertEqual(self.view.loading.winfo_rootx(), self.root.winfo_rootx())
        self.assertEqual(self.view.loading.winfo_rooty(), self.root.winfo_rooty())
        self.assertEqual(self.view.loading.winfo_height(), self.root.winfo_height())
        self.assertGreater(self.view.loading.winfo_width(), self.view.winfo_width())
        self.pump(lambda: not self.view.busy)
        self.assertEqual(self.view.pages["first"].winfo_width(), self.view.winfo_width())
