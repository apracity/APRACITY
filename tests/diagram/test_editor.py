import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from controllab.diagram.editor import Editor
from controllab.diagram.domain import Diagram
from controllab.ui.design_theme import apply_styles,FONT


class Document(Editor):
    def invalidate(self): pass
    def sync(self): pass
    def probe(self,*args): pass


class Editing(unittest.TestCase):
    def test_wire_move_zoom_undo_save(self):
        root=tk.Tk()
        root.withdraw()
        apply_styles(root,FONT)
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as tmp:
            doc=Document(root,tmp)
            try:
                a=doc.add("Step",100,90)
                b=doc.add("First",330,90)
                root.update()
                board=doc.board
                def drag(x,y,u,v):
                    board.event_generate("<ButtonPress-1>",x=x,y=y)
                    board.event_generate("<B1-Motion>",x=u,y=v)
                    board.event_generate("<ButtonRelease-1>",x=u,y=v)
                drag(174,88,260,88)
                self.assertEqual(len(doc.m.wires),1)
                doc.undo()
                self.assertFalse(doc.m.wires)
                doc.undo(True)
                self.assertEqual(doc.m.wires[0].dst,b)
                drag(90,80,110,100)
                self.assertEqual(doc.m.blocks[a].x,50)
                anchor=board.world(120,50)
                board.zoom(1.5,120,50)
                self.assertEqual(anchor,board.world(120,50))
                doc.path=Path(tmp)/"test.cldiagram.json"
                self.assertTrue(doc.save())
                self.assertEqual(Diagram.load(doc.path),doc.m)
                board.svg(Path(tmp)/"out.svg")
            finally:
                doc.destroy()

    def test_workbench_transport(self):
        from time import monotonic, sleep
        from controllab.diagram.workbench import Workbench
        root=tk.Tk()
        root.withdraw()
        apply_styles(root,FONT)
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as tmp:
            doc=Workbench(root,tmp)
            try:
                root.update()
                self.assertGreater(doc.m.view[0],.5)
                plant=doc.m.blocks["plant"]
                cx,cy=doc.board.screen(plant.x+72,plant.y+38)
                self.assertAlmostEqual(cx,doc.board.winfo_width()/2,delta=15)
                self.assertTrue(40<cy<doc.board.winfo_height()-40)
                def press(text):
                    next(b for b in doc.bar.winfo_children()
                         if b.winfo_class()=="TButton" and b.cget("text")==text).invoke()
                def wait():
                    end=monotonic()+12
                    while doc.running and monotonic()<end:
                        root.update()
                        sleep(.005)
                    self.assertIsNotNone(doc.result,doc.note.get())
                    return doc.result.index
                doc.time.set("500")
                press("运行")
                press("暂停")
                n=wait()
                self.assertLess(n,100001)
                press("单步")
                self.assertEqual(wait(),n+1)
                press("运行")
                press("停止")
                self.assertTrue(doc.cancel.is_set())
                self.assertFalse(doc.running)
                doc.time.set("1")
                press("运行")
                self.assertEqual(wait(),201)
            finally:
                doc.destroy()

    def test_csv_drag_and_workspace_signals(self):
        from unittest.mock import patch
        from controllab.diagram.engine import Engine
        from controllab.diagram.workbench import Workbench
        root=tk.Tk()
        root.withdraw()
        apply_styles(root,FONT)
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as tmp:
            doc=Workbench(root,tmp)
            try:
                root.update()
                path=Path(__file__).resolve().parents[2]/"examples"/"servo_step.csv"
                with patch("tkinter.filedialog.askopenfilename",return_value=str(path)), patch("tkinter.simpledialog.askstring",return_value="y"):
                    k=doc.add("CSV",200,120)
                self.assertEqual(len(doc.m.blocks[k].params["y"]),801)
                source=doc.from_data({"t":[0,1],"signal":[0,4]})
                e=Engine(doc.m).run()
                self.assertAlmostEqual(e.data[k,0][0],.12)
                self.assertAlmostEqual(e.data[source,0][100],2.)
            finally:
                doc.destroy()
