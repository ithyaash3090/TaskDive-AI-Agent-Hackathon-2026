"""CLI helper to record and verify TaskDive canonical Judge Sandbox traces."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main() -> int:
    repo_root = Path(__file__).resolve().parent.parent
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))

    from taskdive.memory.store import TaskDiveMemoryStore
    from taskdive.sandbox import (
        DEFAULT_TRACES_DIR,
        record_all_canonical_traces,
        verify_canonical_trace,
    )

    parser = argparse.ArgumentParser(
        description="Record and verify canonical multi-app Judge Sandbox trace bundles."
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=DEFAULT_TRACES_DIR,
        help="Directory to write exported SandboxTraceBundle JSON files.",
    )
    parser.add_argument(
        "--db-path",
        type=Path,
        default=None,
        help="Optional SQLite audit database path (defaults to in-memory).",
    )
    args = parser.parse_args()

    store = TaskDiveMemoryStore(args.db_path or ":memory:")
    try:
        bundles = record_all_canonical_traces(
            output_dir=args.output_dir, store=store
        )
        for scenario_id, bundle in bundles.items():
            check = verify_canonical_trace(bundle, expected_scenario=scenario_id)
            print(
                f"{scenario_id}: passed={check.passed} steps={check.step_count} "
                f"tier1_ratio={check.tier1_ratio:.2f} egress_kb={check.cloud_egress_kb:.1f}"
            )
            if not check.passed:
                for err in check.errors:
                    print(f"  ERROR: {err}")
                return 1
    finally:
        store.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
