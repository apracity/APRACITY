"""Run the complete local test suite and record exactly what was checked."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time
import unittest
from datetime import datetime, timezone


ROOT = Path(__file__).resolve().parents[1]


def test_ids(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from test_ids(test)
        else:
            yield test.id()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-native-capture", action="store_true",
                        help="Explicitly skip only the native PrintWindow screenshot test.")
    args = parser.parse_args()
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    if args.skip_native_capture:
        from test_workflow_ui import WorkflowUITests
        name = "test_90_screenshots_and_toolbar_bounds_at_both_supported_sizes"
        reason = ("Native PrintWindow blocked in this Windows session; capture remains unverified. "
                  "Actual App navigation and separate minimum-size geometry checks still run.")
        setattr(WorkflowUITests, name, unittest.skip(reason)(getattr(WorkflowUITests, name)))
    source_hashes = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                     for p in sorted(ROOT.glob("*.py"))}
    suite = unittest.defaultTestLoader.discover(str(ROOT), pattern="test_*.py")
    ids = list(test_ids(suite))
    started = time.monotonic()
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    changed = [name for name, digest in source_hashes.items()
               if hashlib.sha256((ROOT/name).read_bytes()).hexdigest() != digest]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "suite_profile": "except-native-capture" if args.skip_native_capture else "full",
        "tests_run": result.testsRun,
        "successful": result.wasSuccessful() and not changed,
        "elapsed_seconds": round(time.monotonic()-started, 3),
        "test_ids": ids,
        "failures": [{"id": t.id(), "traceback": tb} for t, tb in result.failures],
        "errors": [{"id": t.id(), "traceback": tb} for t, tb in result.errors],
        "skipped": [{"id": t.id(), "reason": reason} for t, reason in result.skipped],
        "source_sha256": source_hashes,
        "source_changed_during_run": changed,
    }
    (ROOT/"verification"/"all_tests.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("tests_run", "successful", "elapsed_seconds",
                                           "source_changed_during_run")}, ensure_ascii=False))
    return report["successful"]


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
