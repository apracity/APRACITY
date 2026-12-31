import sys,ctypes,time,tempfile
from pathlib import Path
sys.path.insert(0,str(Path.cwd()))
from unittest.mock import patch
import win32gui
from controllab.app import App
from tools.native_capture import capture_hwnd
ctypes.windll.shcore.SetProcessDpiAwareness(1)
out=Path("docs/diagram").resolve()
with tempfile.TemporaryDirectory() as tmp,patch("controllab.app.data_dir",return_value=Path(tmp)),patch("controllab.diagram.editor.data_dir",return_value=Path(tmp)),patch("controllab.ui.debug_ui.list_ports",return_value=[]):
    a=App()
    a.after_cancel(a._startup_id)
    a._startup_id=None
    a.withdraw()
    a.after_cancel(a._reveal_id)
    a._reveal_id=None
    a.rail_items["diagram"].invoke()
    d=a.diagram
    d.wm_maxsize(4000,3000)
    try:
        for arg in sys.argv[1:]:
            label,width,height,index=arg.split("-")
            d.geometry(f"{width}x{height}+0+0")
            a.update()
            d.lesson(int(index))
            a.update()
            assert d.m.view[0]>.2, d.m.view
            t=time.perf_counter()
            if "speed" in d.m.blocks:
                d.board.selected={"speed"}
                d.inspect()
                d.board.draw()
            d.start()
            while d.running and time.perf_counter()-t<35:
                a.update()
                time.sleep(.01)
            assert d.result,d.note.get()
            a.update()
            print(label,d.note.get(),time.perf_counter()-t)
            print(capture_hwnd(win32gui.GetParent(d.winfo_id()),out/(label+".png"),pump=a.update,expected_title=d.title()).reason_text())
    finally:
        d.destroy()
        a.destroy()
