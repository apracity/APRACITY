"""Verify visual transitions preserve the latest navigation and cached panes."""

import sys
import time
import tkinter as tk
import unittest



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

    def test_latest_navigation_is_committed_at_idle_without_windows(self):
        visited = []
        before = self.root.winfo_children()
        for page in ("second", "third"):
            self.view.navigate(page, lambda k=page: (visited.append(k), self.view.show(k)))
        self.assertTrue(self.view.busy)
        self.root.update_idletasks()
        self.assertFalse(self.view.busy)
        self.assertEqual(visited, ["third"])
        self.assertEqual(self.root.winfo_children(), before)
        self.assertFalse(any(isinstance(w, tk.Toplevel) for w in before))

    @unittest.skipUnless(sys.platform == "win32", "Windows maximize and restore")
    def test_maximize_only_allocates_active_pane_then_recaches_on_switch(self):
        page = self.view.pages["second"]
        text = tk.StringVar(self.root, value="retained")
        tk.Entry(page, textvariable=text).pack()
        self.view.show("second")
        self.root.update()
        self.view.show("first")
        old_size = self.view._allocated["second"]
        self.root.state("zoomed")
        self.pump(lambda: self.view._size != old_size and not self.view.busy)
        self.assertFalse(any(isinstance(w, tk.Toplevel) for w in self.root.winfo_children()))
        self.assertEqual(page.winfo_manager(), "")
        self.assertEqual(self.view._allocated["second"], old_size)
        self.assertEqual(self.view._allocated["first"], self.view._size)
        self.root.state("normal")
        self.pump(lambda: self.view._size == old_size and not self.view.busy)
        self.view.show("second")
        self.root.update()
        self.assertTrue(page.winfo_ismapped())
        self.assertEqual(self.view._allocated["second"], self.view._size)
        self.assertEqual(text.get(), "retained")

    def test_resize_updates_only_active_page_without_navigation_work(self):
        self.root.geometry("900x590+28+44")
        self.pump(lambda: self.view.winfo_height() == 590)
        self.assertFalse(self.view.busy)
        self.assertEqual(self.view.pages["first"].winfo_width(), self.view.winfo_width())
        self.assertEqual(self.view.pages["first"].winfo_height(), 590)
        self.assertEqual(set(self.view._allocated), {"first"})
