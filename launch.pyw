import os
import runpy
import sys
import traceback
from pathlib import Path

root = Path(__file__).resolve().parent
sys.path.insert(0, str(root))
os.chdir(root)
try:
    runpy.run_path(str(root / "app.py"), run_name="__main__")
except Exception:
    (root / "startup_error.log").write_text(traceback.format_exc(), encoding="utf-8")
    import ctypes
    ctypes.windll.user32.MessageBoxW(0, "启动失败，详细信息已写入软件目录中的 startup_error.log。", "经典控制实验室", 16)
