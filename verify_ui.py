"""Verify data/control workflows, interactive guidance, tuning, and HWND captures."""
import ctypes
import json
import unittest
from test_workflow_ui import OUT, WorkflowUITests


def run_checks():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(WorkflowUITests)
    names = [test.id().split(".")[-1] for test in suite]
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    failed = {test.id().split(".")[-1] for test, _ in result.failures + result.errors}
    report = {"passed": [name for name in names if name not in failed],
              "failures": [{"test": test.id(), "detail": detail} for test, detail in result.failures + result.errors],
              "tests_run": result.testsRun, "successful": result.wasSuccessful(),
              "callback_errors": WorkflowUITests.errors,
              "capture_scope": "PrintWindow of the laboratory HWND only; no desktop screenshots",
              "hardware": "No physical COM port opened; CL1 uses the real encoder and parser."}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT/"ui_checks.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"tests_run": result.testsRun, "successful": result.wasSuccessful(), "report": str(OUT/"ui_checks.json")}, ensure_ascii=False))
    return result.wasSuccessful()


if __name__ == "__main__":
    raise SystemExit(0 if run_checks() else 1)
