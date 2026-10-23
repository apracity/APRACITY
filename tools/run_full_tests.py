"""Run the complete local test suite and record exactly what was checked."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


def test_ids(suite):
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from test_ids(test)
        else:
            yield test.id()


def source_snapshot():
    files = [*ROOT.glob("*.py"), *ROOT.glob("*.pyw"), *ROOT.glob("requirements*.txt")]
    for folder in ("controllab", "tests", "tools"):
        files.extend((ROOT/folder).rglob("*.py"))
    files.extend(p for p in (ROOT/"packaging").iterdir() if p.is_file())
    files.extend(p for p in (ROOT/"resources").rglob("*") if p.is_file())
    return {p.relative_to(ROOT).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(set(files))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-native-capture", action="store_true",
                        help="Explicitly skip only the native application screenshot test.")
    args = parser.parse_args()
    os.chdir(ROOT)
    sys.path.insert(0, str(ROOT))
    if args.skip_native_capture:
        from tests.test_workflow_ui import WorkflowUITests
        name = "test_90_screenshots_and_toolbar_bounds_at_both_supported_sizes"
        reason = "Native application screenshots were explicitly skipped for this run."
        setattr(WorkflowUITests, name, unittest.skip(reason)(getattr(WorkflowUITests, name)))
    source_hashes = source_snapshot()
    (ROOT/"verification").mkdir(exist_ok=True)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="suite_session_", dir=ROOT/"verification") as session_dir:
        with patch("controllab.app.data_dir", return_value=Path(session_dir)):
            suite = unittest.defaultTestLoader.discover(str(ROOT/"tests"), pattern="test_*.py", top_level_dir=str(ROOT))
            ids = list(test_ids(suite))
            result = unittest.TextTestRunner(verbosity=2).run(suite)
    after = source_snapshot()
    changed = sorted(name for name in set(source_hashes)|set(after)
                     if source_hashes.get(name) != after.get(name))
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "suite_profile": "except-native-capture" if args.skip_native_capture else "full",
        "python": sys.version,
        "session_storage": "isolated temporary directory; user session and steps are not test outputs",
        "tests_run": result.testsRun,
        "successful": result.wasSuccessful() and not changed,
        "elapsed_seconds": round(time.monotonic()-started, 3),
        "test_ids": ids,
        "failures": [{"id": t.id(), "traceback": tb} for t, tb in result.failures],
        "errors": [{"id": t.id(), "traceback": tb} for t, tb in result.errors],
        "skipped": [{"id": t.id(), "reason": reason} for t, reason in result.skipped],
        "passes": result.testsRun-len(result.failures)-len(result.errors)-len(result.skipped),
        "source_sha256": source_hashes,
        "source_changed_during_run": changed,
    }
    (ROOT/"verification").mkdir(exist_ok=True)
    (ROOT/"verification"/"all_tests.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("tests_run", "successful", "elapsed_seconds",
                                           "source_changed_during_run")}, ensure_ascii=False))
    return report["successful"]


if __name__ == "__main__":
    raise SystemExit(0 if main() else 1)
