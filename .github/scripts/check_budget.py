"""Asset size, PR diff scope, and latency/resource budget guard."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

MAX_FILE_BYTES = 5 * 1024 * 1024
MAX_PR_FILES = 35
MAX_PR_LINES = 2500

DISALLOWED_MODEL_EXTENSIONS = {
    ".gguf",
    ".ggml",
    ".bin",
    ".safetensors",
    ".pt",
    ".pth",
    ".onnx",
    ".ckpt",
    ".h5",
    ".pb",
    ".tflite",
}

SKIP_DIRS = {
    ".git",
    "__pycache__",
    ".venv",
    "venv",
    ".pytest_cache",
    ".ruff_cache",
    ".taskdive",
    "models",
    "tools",
    "node_modules",
}


def run_git(args: list[str]) -> tuple[int, str]:
    """Run a git command and return (returncode, stdout)."""
    proc = subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode, proc.stdout.strip()


def resolve_diff_base(explicit_base: str | None) -> str | None:
    """Resolve git base ref for PR diff checks."""
    candidates = []
    if explicit_base:
        candidates.extend([f"origin/{explicit_base}", explicit_base])
    candidates.extend(["origin/main", "main", "HEAD~1"])

    for ref in candidates:
        code, _ = run_git(["rev-parse", "--verify", "--quiet", ref])
        if code == 0:
            return ref
    return None


def check_asset_budgets(paths: list[Path]) -> list[str]:
    """Reject large binaries and committed model weights."""
    errors: list[str] = []
    for path in paths:
        if not path.is_file():
            continue
        if path.suffix.lower() in DISALLOWED_MODEL_EXTENSIONS:
            errors.append(
                f"{path}: model/binary weight files must not be committed to Git"
            )
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            mb = size / (1024 * 1024)
            errors.append(f"{path}: file size {mb:.2f} MiB exceeds 5.00 MiB budget")
    return errors


def check_pr_diff_budget(base_ref: str) -> list[str]:
    """Ensure PR file count and diff lines stay within reviewable phase scope."""
    code, numstat = run_git(["diff", "--numstat", f"{base_ref}...HEAD"])
    if code != 0:
        code, numstat = run_git(["diff", "--numstat", base_ref, "HEAD"])
    if code != 0:
        return [f"Unable to compute git diff against '{base_ref}'"]

    if not numstat:
        return []

    changed_files = 0
    total_lines = 0
    for line in numstat.splitlines():
        parts = line.split("\t")
        if len(parts) < 3:
            continue
        changed_files += 1
        added, deleted = parts[0], parts[1]
        if added.isdigit():
            total_lines += int(added)
        if deleted.isdigit():
            total_lines += int(deleted)

    errors: list[str] = []
    if changed_files > MAX_PR_FILES:
        errors.append(
            f"PR changes {changed_files} files (limit: {MAX_PR_FILES} files)"
        )
    if total_lines > MAX_PR_LINES:
        errors.append(
            f"PR modifies {total_lines} lines (limit: {MAX_PR_LINES} lines)"
        )
    print(
        f"PR diff stats vs {base_ref}: "
        f"{changed_files} file(s), {total_lines} line(s) changed."
    )
    return errors


def check_slo_budget_file(root: Path) -> list[str]:
    """Validate optional budget.json and benchmark results against SLO bounds."""
    budget_path = root / "budget.json"
    if not budget_path.is_file():
        return []

    errors: list[str] = []
    try:
        budget = json.loads(budget_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        return [f"budget.json: invalid JSON ({exc.msg})"]

    slo_checks = {
        "max_cloud_egress_kb": lambda v: not isinstance(v, bool) and v == 0,
        "tier1_uia_max_ms": lambda v: (
            isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= 50
        ),
        "tier2_vlm_crop_max_ms": lambda v: (
            isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v <= 5000
        ),
        "max_roi_crop_px": lambda v: (
            isinstance(v, int) and not isinstance(v, bool) and 0 < v <= 1280
        ),
    }
    for key, validator in slo_checks.items():
        if key in budget and not validator(budget[key]):
            errors.append(
                f"budget.json: '{key}' value {budget[key]!r} violates SLO ceiling"
            )

    results_path = root / "tests" / "benchmarks" / "results.json"
    if results_path.is_file():
        try:
            results = json.loads(results_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            return errors + [f"tests/benchmarks/results.json: invalid JSON ({exc.msg})"]
        for key, max_val in budget.items():
            if (
                key in results
                and isinstance(max_val, (int, float))
                and not isinstance(max_val, bool)
                and isinstance(results[key], (int, float))
                and not isinstance(results[key], bool)
                and results[key] > max_val
            ):
                errors.append(
                    f"Benchmark '{key}' ({results[key]}) exceeds budget ({max_val})"
                )
    return errors


def iter_all_repo_files(root: Path) -> list[Path]:
    """Return all tracked files when inside Git, else non-ignored files."""
    code, tracked = run_git(["ls-files"])
    if code == 0 and tracked:
        return [root / line for line in tracked.splitlines() if line.strip()]
    return [
        p
        for p in sorted(root.rglob("*"))
        if p.is_file() and not any(part in SKIP_DIRS for part in p.parts)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(
        description="TaskDive PR and resource budget checker"
    )
    parser.add_argument("--mode", choices=["pr", "main"], default="pr")
    args = parser.parse_args()

    root = Path.cwd()
    errors: list[str] = []

    if args.mode == "pr":
        base_ref = resolve_diff_base(os.environ.get("BASE_REF"))
        if base_ref:
            code, changed_out = run_git(["diff", "--name-only", f"{base_ref}...HEAD"])
            if code != 0:
                code, changed_out = run_git(["diff", "--name-only", base_ref, "HEAD"])
            changed_paths = [
                root / line for line in changed_out.splitlines() if line.strip()
            ]
            errors.extend(check_asset_budgets(changed_paths))
            errors.extend(check_pr_diff_budget(base_ref))
        else:
            print("No diff base found; scanning working files for asset budgets.")
            errors.extend(check_asset_budgets(iter_all_repo_files(root)))
    else:
        errors.extend(check_asset_budgets(iter_all_repo_files(root)))

    errors.extend(check_slo_budget_file(root))

    if errors:
        print("Budget check failed:")
        for err in errors:
            print(f"  - {err}")
        return 1

    print(f"Budget check passed ({args.mode} mode).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
