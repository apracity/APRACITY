import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import patch

from controllab.app import App


class VisualTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as folder, patch("controllab.app.data_dir",return_value=Path(folder)), patch("controllab.ui.debug_ui.list_ports",return_value=[]):
            app = cls.app = App()
            app.after_cancel(app._startup_id)
            app._startup_id = None
            app.auto.set(False)
            app.geometry("1366x768")
            app.update()
            cls.eager = set(vars(app))
            cls.addClassCleanup(app.destroy)

    def test_startup_and_context(self):
        a = self.app
        self.assertFalse({"review_panel","identification","deployment_panel","design_panel"} & self.eager)
        for key, part in (("debug","Bd"),("signal","Hz"),("data","待导入"),("review","未登记"),("help","")):
            a.show_page(key)
            a.update_context()
            text = a.page_subtitle["text"]
            self.assertIn(part,text)
            self.assertNotIn("PID",text)
            if key=="help":
                self.assertEqual(text,"")

    def test_rail_and_tools(self):
        a = self.app
        a.toggle_sidebar()
        self.assertTrue(all(not b["text"] and b["image"] for b in a.rail_items.values()))
        a.toggle_sidebar()
        a.open_frequency()
        a.update()
        self.assertEqual(a.active_rail,"analysis")
        self.assertFalse(a.manual_tools.winfo_manager())
        a.open_time_domain()
        a.update()
        self.assertEqual(a.active_rail,"sim")
        self.assertTrue(a.manual_tools.winfo_manager())
        self.assertTrue(a.cancel_button.instate(["disabled"]))

    def test_health_tab_and_steps(self):
        a = self.app
        a.open_capture_health()
        a.update()
        self.assertIn("capture_health", vars(a))
        a.open_capture()
        a.editor.show_steps.set(True)
        a.editor.toggle_steps()
        previous = a.variables["kp"].get()
        a.field_adjusters["kp"][1].invoke()
        self.assertNotEqual(a.variables["kp"].get(),previous)
        a.variables["kp"].set(previous)
        a.editor.show_steps.set(False)
        a.editor.toggle_steps()

    def test_linked_cursor(self):
        a = self.app
        a.open_time_domain()
        a.run()
        a.update()
        plot = a.response_plot
        l,t,r,b,*_ = plot.geometry_data()
        plot.hover(SimpleNamespace(x=(l+r)/2,y=(t+b)/2))
        self.assertEqual(plot.cursor,a.control_plot.cursor)
        self.assertTrue(a.control_plot.find_withtag("cursor"))
        plot.clear_cursor()
        self.assertFalse(a.control_plot.find_withtag("cursor"))
