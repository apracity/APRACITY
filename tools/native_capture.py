"""Bounded, own-window-only native screenshot capture.

``PrintWindow`` used by the UI screenshot test can block forever: it sends a
synchronous ``WM_PRINT`` to the Tk window, and when the Tk event loop is
pumping at the same time the GUI thread can wedge inside the native round-trip
(and even a daemon thread would then keep the process hung).  That was the
native-capture stall recorded in ``verification/native_capture_status.json``.

The capture here is deliberately different:

* ``BitBlt`` copies the window's *client area* from the HWND's own window DC.
  It does not post or send a cross-thread print message, so it cannot wait on
  the Tk event loop.
* The GDI call still runs in a disposable child process.  The parent pumps Tk
  so the window stays alive, waits on a hard deadline, and kills the child if
  the call ever wedges.  A blocked GDI/DWM call is therefore bounded by
  ``attempt_timeout`` instead of hanging the test suite.
* Only ``GetWindowDC(hwnd)`` is used.  The desktop DC (``GetDC(NULL)``), screen
  grabs, and other windows are never touched: the child refuses the desktop
  window, checks the expected window title, and blits only the client-area
  rectangle of that HWND.

Blank or failed captures are reported as a structured failure; the caller
turns that into ``unittest.SkipTest`` with a concrete reason, so a session that
cannot render screenshots is never silently counted as a pass.
"""

from __future__ import annotations

import argparse
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import subprocess
import sys
import time

#: Default wall-clock budget for one native capture attempt.
DEFAULT_ATTEMPT_TIMEOUT = 8.0


@dataclass
class CaptureAttempt:
    mode: str = "bitblt-client"
    ok: bool = False
    timed_out: bool = False
    returncode: int | None = None
    elapsed: float = 0.0
    reason: str = ""
    detail: dict = field(default_factory=dict)

    def summary(self) -> str:
        state = "ok" if self.ok else ("timed out" if self.timed_out else "failed")
        text = f"{self.mode} {state} after {self.elapsed:.2f}s"
        if self.reason:
            text += f": {self.reason}"
        return text


@dataclass
class CaptureResult:
    ok: bool
    method: str = ""
    path: str = ""
    width: int = 0
    height: int = 0
    reason: str = ""
    elapsed: float = 0.0
    attempts: list[CaptureAttempt] = field(default_factory=list)

    def reason_text(self) -> str:
        if self.ok:
            return f"captured {self.width}x{self.height} with {self.method} in {self.elapsed:.2f}s"
        parts = [attempt.summary() for attempt in self.attempts]
        return "; ".join(parts) or (self.reason or "native capture failed")


def capture_hwnd(hwnd: int, path, *, pump=None, expected_title: str | None = None,
                 attempt_timeout: float = DEFAULT_ATTEMPT_TIMEOUT) -> CaptureResult:
    """Capture the client area of ``hwnd`` into ``path`` with a hard time bound.

    ``pump`` is called while the child runs; pass ``app.update`` so the Tk
    window keeps processing its normal events.  The function never blocks
    longer than ``attempt_timeout`` plus a small kill/teardown margin.
    """
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    # The child only replaces the target atomically after a complete,
    # non-blank capture, so a failed attempt leaves older artifacts intact.

    started = time.monotonic()
    attempt = _run_child(hwnd, target, pump=pump,
                         expected_title=expected_title, timeout=attempt_timeout)
    if not attempt.ok:
        return CaptureResult(ok=False, path=str(target),
                             elapsed=time.monotonic() - started,
                             attempts=[attempt],
                             reason=attempt.reason or "native capture failed")
    detail = attempt.detail
    return CaptureResult(ok=True, method=attempt.mode, path=str(target),
                         width=int(detail.get("width", 0)),
                         height=int(detail.get("height", 0)),
                         elapsed=time.monotonic() - started,
                         attempts=[attempt])


def _run_child(hwnd, target, *, pump, expected_title, timeout):
    command = [sys.executable, str(Path(__file__).resolve()),
               "--hwnd", str(int(hwnd)), "--path", str(target)]
    if expected_title is not None:
        command.extend(["--title", expected_title])

    environment = dict(os.environ)
    environment["PYTHONIOENCODING"] = "utf-8"
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    started = time.monotonic()
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        text=True, encoding="utf-8", errors="replace", env=environment,
        creationflags=creationflags, cwd=str(Path(__file__).resolve().parent))
    attempt = CaptureAttempt()
    timed_out = False
    try:
        deadline = started + timeout
        while process.poll() is None:
            if pump is not None:
                pump()
            if time.monotonic() >= deadline:
                timed_out = True
                break
            time.sleep(0.01)
    except BaseException:
        _kill(process)
        raise
    if timed_out:
        _kill(process)

    attempt.elapsed = time.monotonic() - started
    attempt.timed_out = timed_out
    stdout, stderr = _collect(process)
    attempt.returncode = process.returncode

    if timed_out:
        attempt.reason = (f"child process killed after {timeout:.1f}s deadline; "
                          f"the native BitBlt call never returned")
        return attempt

    payload = _parse_payload(stdout)
    if process.returncode != 0 or payload is None or not payload.get("ok"):
        if payload is not None and payload.get("reason"):
            attempt.reason = str(payload["reason"])
        elif stderr.strip():
            attempt.reason = stderr.strip().splitlines()[-1][:400]
        else:
            attempt.reason = f"child exited with code {process.returncode} and no result"
        return attempt

    detail = payload.get("detail") or {}
    width, height = detail.get("width"), detail.get("height")
    if not isinstance(width, int) or not isinstance(height, int):
        attempt.reason = "child did not report the captured size"
        return attempt
    problem = _verify_file(target, width, height)
    if problem:
        attempt.reason = problem
        return attempt
    attempt.ok = True
    attempt.detail = detail
    return attempt


def _kill(process):
    for action in (process.kill, lambda: process.wait(timeout=5)):
        try:
            action()
        except Exception:
            pass


def _collect(process):
    try:
        return process.communicate(timeout=5)
    except Exception:
        for stream in (process.stdout, process.stderr):
            try:
                stream.close()
            except Exception:
                pass
        try:
            process.wait(timeout=2)
        except Exception:
            pass
        return "", "child output could not be collected"


def _parse_payload(stdout):
    for line in reversed((stdout or "").splitlines()):
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict):
            return payload
    return None


def _verify_file(path, width, height):
    try:
        stat = path.stat()
    except OSError:
        return "child reported success but produced no screenshot file"
    if stat.st_size <= 0:
        return "child produced an empty screenshot file"
    with path.open("rb") as stream:
        signature = stream.read(8)
    if signature != b"\x89PNG\r\n\x1a\n":
        return "child produced a non-PNG screenshot file"
    try:
        from PIL import Image
        with Image.open(path) as image:
            image.load()
            if image.size != (width, height):
                return (f"captured image is {image.size[0]}x{image.size[1]}, "
                        f"child reported {width}x{height}")
    except Exception as exc:  # pragma: no cover - defensive
        return f"captured PNG could not be validated: {exc}"
    return ""


# ---------------------------------------------------------------------------
# Child process side
# ---------------------------------------------------------------------------

def _child_capture(args) -> int:
    payload = {"ok": False, "reason": "", "detail": {}}
    absolute = str(Path(args.path).resolve())
    temp_path = Path(absolute + f".{os.getpid()}.tmp.png")
    try:
        image, detail = _render(args.hwnd, args.title)
        detail["width"], detail["height"] = image.size
        payload["detail"] = detail
        temp_path.unlink(missing_ok=True)
        image.save(temp_path)
        os.replace(temp_path, absolute)
        payload["ok"] = True
    except Exception as exc:
        payload["reason"] = f"{type(exc).__name__}: {exc}"[:600]
    finally:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
    print(json.dumps(payload, ensure_ascii=True), flush=True)
    return 0 if payload["ok"] else 1


def _render(hwnd, expected_title):
    import ctypes
    # Match the per-process awareness of the window under test. Otherwise
    # GetClientRect virtualizes pixels on 125/150% desktops and crops BitBlt.
    if getattr(ctypes.windll, "shcore", None):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    import win32con
    import win32gui
    import win32ui
    from PIL import Image

    if not hwnd or hwnd == win32gui.GetDesktopWindow():
        raise RuntimeError("refusing to capture the desktop window")
    if not win32gui.IsWindow(hwnd):
        raise RuntimeError(f"HWND {hwnd} is not a valid window")
    if win32gui.IsIconic(hwnd):
        raise RuntimeError("window is minimized; own-window capture is blank")
    if expected_title is not None:
        title = win32gui.GetWindowText(hwnd)
        if title != expected_title:
            raise RuntimeError(f"unexpected window title {title!r}")

    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    client_left, client_top, client_right, client_bottom = win32gui.GetClientRect(hwnd)
    width, height = client_right - client_left, client_bottom - client_top
    if width <= 0 or height <= 0:
        raise RuntimeError(f"invalid client size {width}x{height}")
    origin_x, origin_y = win32gui.ClientToScreen(hwnd, (client_left, client_top))
    offset_x, offset_y = origin_x - left, origin_y - top
    if offset_x < 0 or offset_y < 0:
        raise RuntimeError(f"client area lies outside the window rect ({offset_x}, {offset_y})")

    window_dc = win32gui.GetWindowDC(hwnd)
    source = memory = bitmap = None
    try:
        source = win32ui.CreateDCFromHandle(window_dc)
        memory = source.CreateCompatibleDC()
        bitmap = win32ui.CreateBitmap()
        bitmap.CreateCompatibleBitmap(source, width, height)
        memory.SelectObject(bitmap)
        rendered = ctypes.windll.gdi32.BitBlt(
            memory.GetSafeHdc(), 0, 0, width, height,
            source.GetSafeHdc(), offset_x, offset_y, win32con.SRCCOPY)
        if not rendered:
            raise RuntimeError("BitBlt from this application's window DC failed")
        bits = bitmap.GetBitmapBits(True)
    finally:
        if bitmap is not None:
            try:
                win32gui.DeleteObject(bitmap.GetHandle())
            except Exception:
                pass
        if memory is not None:
            try:
                memory.DeleteDC()
            except Exception:
                pass
        if source is not None:
            try:
                source.DeleteDC()
            except Exception:
                pass
        try:
            win32gui.ReleaseDC(hwnd, window_dc)
        except Exception:
            pass

    image = Image.frombuffer("RGB", (width, height), bits, "raw", "BGRX", 0, 1)
    extrema = image.getextrema()
    span = max(high - low for low, high in extrema)
    if span <= 20:
        raise RuntimeError(f"blank application capture (channel span {span})")
    detail = {"offset": [offset_x, offset_y], "window_rect": [left, top, right, bottom],
              "client_size": [width, height],
              "extrema": [list(pair) for pair in extrema], "span": span}
    return image, detail


def _build_parser():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hwnd", type=int, required=True)
    parser.add_argument("--path", required=True)
    parser.add_argument("--title", default=None)
    return parser


def main(argv=None):
    args = _build_parser().parse_args(argv)
    return _child_capture(args)


if __name__ == "__main__":
    raise SystemExit(main())
