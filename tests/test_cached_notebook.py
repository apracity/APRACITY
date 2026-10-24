"""Withdrawn native-Tk checks for pane caching and public tab identifiers."""
import tkinter as tk
from tkinter import ttk
import unittest
from unittest.mock import patch

from controllab.ui.cached_notebook import CachedNotebook


class CachedNotebookTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.geometry("900x600")
        self.errors = []
        self.root.report_callback_exception = lambda kind, value, trace: self.errors.append(str(value))
        self.notebook = CachedNotebook(self.root)
        self.notebook.place(x=0, y=0, width=640, height=360)
        self.a, self.b = ttk.Frame(self.notebook), ttk.Frame(self.notebook)
        ttk.Label(self.a, text="Alpha content").pack()
        ttk.Label(self.b, text="Beta content").pack()
        self.notebook.add(self.a, text="Alpha")
        self.notebook.add(self.b, text="Beta")
        self.root.update_idletasks()

    def tearDown(self):
        self.assertFalse(self.root.winfo_viewable())
        if self.notebook is not None:
            self.notebook.destroy()
        self.root.update()
        self.root.destroy()
        self.assertEqual(self.errors, [])

    @staticmethod
    def size(widget):
        return widget.winfo_width(), widget.winfo_height()

    def native_tabs(self):
        return self.notebook.tk.splitlist(self.notebook.tk.call(self.notebook._w, "tabs"))

    def test_public_ids_and_options_refer_to_real_panes(self):
        self.assertEqual(self.notebook.tabs(), (str(self.a), str(self.b)))
        self.assertEqual(self.notebook.select(), str(self.a))
        self.assertEqual(self.notebook.index(self.b), 1)
        self.assertEqual(self.notebook.index("end"), 2)
        self.assertEqual(self.notebook.tab(str(self.b), "text"), "Beta")
        self.notebook.select(1)
        self.assertEqual(self.notebook.select(), str(self.b))
        self.assertEqual(self.notebook.index("current"), 1)
        self.notebook.tab(self.b, text="Renamed")
        self.assertEqual(self.notebook.tab(self.b)["text"], "Renamed")

    def test_initial_warmup_then_resize_only_active_pane(self):
        initial = self.size(self.b)
        self.assertGreater(initial[0], 1)
        self.assertGreater(initial[1], 1)
        self.assertEqual(self.size(self.a), initial)
        self.notebook.place_configure(width=800, height=480)
        self.root.update_idletasks()
        enlarged = self.size(self.a)
        self.assertGreater(enlarged[0], initial[0])
        self.assertGreater(enlarged[1], initial[1])
        self.assertEqual(self.size(self.b), initial)
        self.notebook.select(self.b)
        self.root.update_idletasks()
        self.assertEqual(self.size(self.b), enlarged)
        self.assertEqual(self.a.winfo_manager(), "place")
        self.assertEqual(self.b.winfo_manager(), "place")

    def test_transient_one_pixel_placeholder_keeps_valid_viewport(self):
        self.notebook.select(self.b)
        self.root.update_idletasks()
        previous = self.size(self.b)
        placeholder = self.notebook.nametowidget(self.native_tabs()[1])
        with patch.object(placeholder, "winfo_width", return_value=1), patch.object(placeholder, "winfo_height", return_value=1):
            self.notebook._layout()
            self.root.update_idletasks()
        self.assertEqual(self.size(self.b), previous)
        with patch.object(self.b, "tkraise", wraps=self.b.tkraise) as raised:
            self.notebook._layout()
            self.notebook._layout()
            raised.assert_not_called()

    def test_native_tcl_selection_raises_actual_pane(self):
        # Mouse/class bindings invoke the Tcl widget command, bypassing select().
        self.notebook.tk.call(self.notebook._w, "select", self.native_tabs()[1])
        self.root.update()
        self.assertEqual(self.notebook.select(), str(self.b))
        stacking = self.notebook.tk.splitlist(self.notebook.tk.call("winfo", "children", self.notebook._w))
        self.assertEqual(stacking[-1], str(self.b))
        self.assertEqual(self.a.winfo_manager(), "place")

    def test_hide_restore_insert_and_forget(self):
        self.notebook.hide(self.a)
        self.assertIn(str(self.a), self.notebook.tabs())
        self.assertEqual(self.a.winfo_manager(), "")
        self.notebook.add(self.a)
        self.assertEqual(self.a.winfo_manager(), "place")
        self.notebook.tab(self.a, state="hidden")
        self.assertEqual(self.a.winfo_manager(), "")
        self.notebook.tab(self.a, state="normal")
        self.notebook.insert(0, self.b)
        self.assertEqual(self.notebook.tabs(), (str(self.b), str(self.a)))
        self.notebook.forget(self.a)
        self.assertEqual(self.notebook.tabs(), (str(self.b),))
        self.assertEqual(self.a.winfo_manager(), "")
        self.assertTrue(self.a.winfo_exists())
        self.notebook.insert("end", self.a, text="Restored")
        self.assertEqual(self.notebook.tabs(), (str(self.b), str(self.a)))
        self.assertEqual(self.notebook.tab(self.a, "text"), "Restored")

    def test_destroyed_pane_is_removed_from_native_tabs_and_mappings(self):
        self.a.destroy()
        self.root.update()
        self.assertEqual(self.notebook.tabs(), (str(self.b),))
        self.assertEqual(len(self.native_tabs()), 1)
        self.notebook.select(self.b)
        self.assertEqual(self.notebook.select(), str(self.b))

    def test_hiding_current_tab_targets_pane_selected_before_mutation(self):
        self.assertEqual(self.notebook.select(), str(self.a))
        self.notebook.tab("current", state="hidden")
        self.root.update_idletasks()
        self.assertEqual(self.notebook.select(), str(self.b))
        self.assertEqual(self.notebook.tab(self.a, "state"), "hidden")
        self.assertEqual(self.a.winfo_manager(), "")
        self.assertEqual(self.notebook.tab(self.b, "state"), "normal")
        self.assertEqual(self.b.winfo_manager(), "place")

    def test_notebook_destroy_cancels_queued_layout(self):
        self.notebook._schedule()
        self.notebook.destroy()
        self.notebook = None
        self.root.update()
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    unittest.main()
