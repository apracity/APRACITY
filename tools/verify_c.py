"""Verify generated controllers in isolated C processes."""
import json
from pathlib import Path
import unittest

from tests import test_c_export


def main():
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(test_c_export.GeneratedCControllerTests)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    report = {"successful": result.wasSuccessful(), "tests_run": result.testsRun,
              "skipped": [{"test": t.id(), "reason": why} for t, why in result.skipped],
              "parity": test_c_export.PARITY_SUMMARY,
              "execution": "isolated C executable; no DLL loaded into Python"}
    output = Path(__file__).resolve().parents[1]/"verification"/"c_parity.json"
    output.parent.mkdir(exist_ok=True)
    output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return result.wasSuccessful()


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
