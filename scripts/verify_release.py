"""Final TaskDive release validation CLI across egress, HITL, traces, and Studio."""

from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    from taskdive.sandbox import run_release_audit

    report = run_release_audit()
    print(
        f"Release audit: passed={report.passed} checks={len(report.checks_run)} "
        f"traces_verified={report.canonical_traces_verified} "
        f"cloud_egress_kb={report.cloud_egress_kb:.1f}"
    )
    if not report.passed:
        for item in report.failures:
            print(f"  FAILURE: {item}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
