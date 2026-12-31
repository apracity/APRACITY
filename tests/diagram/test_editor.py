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
