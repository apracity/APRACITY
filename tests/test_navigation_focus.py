"""Real native mouse, keyboard and lifecycle regressions for cached panes.

Run only when no independent paint sampler is active:
    python -m unittest tests.test_navigation_focus -v
These tests deliberately map and focus their own Tk window. They never create
the application, read user experiments, or access physical serial/Bluetooth.
"""
import tkinter as tk
from tkinter import ttk
import unittest

from controllab.ui.cached_notebook import CachedNotebook


class NavigationFocusTests(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title('ControlLab keyboard regression')
        self.root.geometry('720x440+40+40')
        self.errors = []
        self.root.attributes('-topmost', True)
        self.root.tk.createcommand('capture_bgerror', self.errors.append)
        self.root.tk.call('proc', 'bgerror', 'message', 'capture_bgerror $message')
        self.root.report_callback_exception = lambda kind, value, trace: self.errors.append(
            f'{kind.__name__}: {value}')
        self.external_binding = self.root.bind('<Tab>', lambda event: None, add='+')
        self.notebook = CachedNotebook(self.root)
        self.notebook.pack(fill='both', expand=True)
        self.pages = [ttk.Frame(self.notebook) for _ in range(3)]
        for index, page in enumerate(self.pages):
            self.notebook.add(page, text=f'Panel {index + 1}',
                              state='disabled' if index == 2 else 'normal')
        self.first, self.second = ttk.Entry(self.pages[0]), ttk.Entry(self.pages[0])
        self.disabled = ttk.Entry(self.pages[0], state='disabled')
        self.hidden = ttk.Entry(self.pages[1])
        self.disabled_pane_entry = ttk.Entry(self.pages[2])
        for entry in (self.first, self.second, self.disabled, self.hidden, self.disabled_pane_entry):
            entry.pack(padx=12, pady=6)
        self.outside = ttk.Button(self.root, text='Outside notebook')
        self.outside.pack()
        self.root.update_idletasks()
        self.root.deiconify()
        self.root.update()
        self.root.focus_force()
        self.first.focus_set()
        self.root.update()
        self.assertEqual(self.root.state(), 'normal')
        self.assertEqual(self.root.focus_get(), self.first)

    def tearDown(self):
        try:
            self.root.destroy()
            self.root.tk.call('update')
        finally:
            self.root.tk.deletecommand('capture_bgerror')
            self.assertEqual(self.errors, [])

    def key(self, sequence):
        focused = self.root.focus_get()
        self.assertIsNotNone(focused)
        focused.event_generate(sequence)
        self.root.update()
        return self.root.focus_get()

    def click_tab(self, notebook, pane):
        expected = notebook.index(pane)
        for y in range(3, min(44, notebook.winfo_height()), 3):
            for x in range(3, notebook.winfo_width(), 4):
                try:
                    index = int(notebook.index(f'@{x},{y}'))
                except (tk.TclError, ValueError):
                    continue
                if index == expected:
                    import os
                    if os.name == 'nt':
                        import win32gui
                        hit = win32gui.WindowFromPoint((notebook.winfo_rootx()+x, notebook.winfo_rooty()+y))
                        self.assertEqual(hit, notebook.winfo_id(), 'A cached pane or another window covers the native tab')
                    notebook.event_generate('<Button-1>', x=x, y=y)
                    notebook.event_generate('<ButtonRelease-1>', x=x, y=y)
                    self.root.update()
                    return
        self.fail(f'No visible native tab hit area for {pane}')

    def test_tab_and_shift_tab_skip_covered_panes_and_disabled_controls(self):
        self.assertEqual(self.key('<Tab>'), self.second)
        self.assertEqual(self.key('<Tab>'), self.outside)
        self.assertEqual(self.key('<Shift-Tab>'), self.second)
        self.assertEqual(self.key('<Shift-Tab>'), self.first)
        observed = set()
        for _ in range(20):
            target = self.key('<Tab>')
            observed.add(target)
            self.assertNotIn(target, (self.hidden, self.disabled, self.disabled_pane_entry))
        self.assertIn(self.first, observed)
        self.assertIn(self.outside, observed)

    def test_native_mouse_switch_returns_real_id_and_focuses_real_entry(self):
        changes = []
        self.notebook.bind('<<NotebookTabChanged>>',
                           lambda event: changes.append(self.notebook.select()), add='+')
        self.click_tab(self.notebook, self.pages[1])
        self.assertEqual(self.notebook.select(), str(self.pages[1]))
        self.assertEqual(self.notebook.tabs()[1], str(self.pages[1]))
        self.assertEqual(self.notebook.index('current'), 1)
        self.assertEqual(self.root.focus_get(), self.hidden)
        self.assertIn(str(self.pages[1]), changes)

    def test_native_arrows_and_control_tab_keep_notebook_focus_and_skip_disabled_tab(self):
        self.notebook.focus_set()
        self.root.update()
        self.key('<Right>')
        self.assertEqual(self.notebook.select(), str(self.pages[1]))
        self.assertEqual(self.root.focus_get(), self.notebook)
        self.key('<Control-Tab>')
        self.assertEqual(self.notebook.select(), str(self.pages[0]))
        self.assertEqual(self.root.focus_get(), self.notebook)
        self.key('<Control-Shift-Tab>')
        self.assertEqual(self.notebook.select(), str(self.pages[1]))
        self.assertEqual(self.root.focus_get(), self.notebook)

    def test_programmatic_select_preserves_external_focus_and_reclick_focuses_notebook(self):
        self.outside.focus_set()
        self.root.update()
        self.notebook.select(self.pages[1])
        self.root.update()
        self.assertEqual(self.root.focus_get(), self.outside)
        self.click_tab(self.notebook, self.pages[1])
        self.assertEqual(self.root.focus_get(), self.notebook)

    def test_programmatic_selection_cannot_leave_typing_in_a_covered_pane(self):
        self.first.focus_set()
        self.root.update()
        self.notebook.select(self.pages[1])
        self.root.update()
        self.assertEqual(self.root.focus_get(), self.notebook)
        self.notebook.event_generate('<KeyPress-a>')
        self.root.update()
        self.assertEqual(self.first.get(), '')

    def test_nested_selection_and_focus_follow_both_selected_ancestor_panes(self):
        nested = CachedNotebook(self.pages[1])
        nested.pack(fill='both', expand=True)
        panes = [ttk.Frame(nested) for _ in range(2)]
        entries = []
        for index, pane in enumerate(panes):
            nested.add(pane, text=f'Nested {index + 1}')
            entry = ttk.Entry(pane)
            entry.pack()
            entries.append(entry)
        self.notebook.select(self.pages[1])
        self.root.update()
        entries[0].focus_set()
        self.root.update()
        for _ in range(20):
            target = self.key('<Tab>')
            self.assertNotIn(target, (entries[1], self.first, self.second, self.disabled_pane_entry))
        self.click_tab(nested, panes[1])
        self.assertEqual(self.root.focus_get(), entries[1])
        self.notebook.select(self.pages[0])
        self.root.update()
        self.notebook.select(self.pages[1])
        self.root.update()
        self.assertEqual(nested.select(), str(panes[1]))
        nested.focus_set()
        self.root.update()
        self.key('<Control-Tab>')
        self.assertEqual(nested.select(), str(panes[0]))
        self.assertEqual(self.notebook.select(), str(self.pages[1]))

    def test_destroy_with_pending_selection_preserves_external_bindings(self):
        self.notebook.select(self.pages[1])
        self.notebook.destroy()
        self.root.update()
        tab_binding = self.root.bind('<Tab>')
        self.assertIn(self.external_binding, tab_binding)
        # Empty root registries stay alive until root destruction so an
        # in-flight child Destroy binding cannot refer to a deleted command.
        self.outside.focus_set()
        self.root.update()
        self.assertEqual(self.key('<Tab>'), self.outside)
        self.assertEqual(self.errors, [])


if __name__ == '__main__':
    unittest.main()
