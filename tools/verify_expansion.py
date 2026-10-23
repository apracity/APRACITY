"""Compatibility entry point for workflow, guidance, and tuning verification."""
from tools.verify_ui import run_checks

if __name__ == "__main__":
    raise SystemExit(0 if run_checks() else 1)
