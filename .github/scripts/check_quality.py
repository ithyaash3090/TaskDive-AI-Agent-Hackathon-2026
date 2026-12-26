"""Repository quality check script for PR and main CI pipelines."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path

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

TEXT_EXTENSIONS = {
    ".py",
    ".md",
    ".yml",
    ".yaml",
    ".json",
    ".toml",
    ".html",
    ".css",
    ".js",
    ".txt",
}

FORBIDDEN_DEBUG_MODULES = {"pdb", "ipdb"}
FORBIDDEN_DEBUG_CALLS = {"breakpoint"}


def iter_repo_files(root: Path) -> list[Path]:
    """Return all non-ignored files under root in deterministic order."""
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        files.append(path)
    return files


def check_conflict_markers(path: Path, text: str) -> list[str]:
    """Detect unresolved git merge conflict markers in text."""
    errors: list[str] = []
    in_conflict = False
    for line_no, line in enumerate(text.splitlines(), start=1):
        if line.startswith("<<<<<<< "):
            in_conflict = True
            errors.append(f"{path}:{line_no}: conflict start marker found")
        elif in_conflict and line.strip() == "=======":
            errors.append(f"{path}:{line_no}: conflict separator marker found")
        elif line.startswith(">>>>>>> "):
            in_conflict = False
            errors.append(f"{path}:{line_no}: conflict end marker found")
    return errors


def check_python_ast(path: Path, text: str) -> list[str]:
    """Validate Python syntax and reject leftover debugger hooks."""
    errors: list[str] = []
    try:
        tree = ast.parse(text, filename=str(path))
    except SyntaxError as exc:
        return [f"{path}:{exc.lineno}: syntax error: {exc.msg}"]

    # Skip debugger-name self-reference in this script file.
    if path.as_posix().endswith(".github/scripts/check_quality.py"):
        return errors

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".")[0] in FORBIDDEN_DEBUG_MODULES:
                    errors.append(
                        f"{path}:{node.lineno}: debug import '{alias.name}' not allowed"
                    )
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module
            and node.module.split(".")[0] in FORBIDDEN_DEBUG_MODULES
        ):
            errors.append(
                f"{path}:{node.lineno}: debug import '{node.module}' not allowed"
            )
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in FORBIDDEN_DEBUG_CALLS
        ):
            errors.append(
                f"{path}:{node.lineno}: debug call '{node.func.id}()' not allowed"
            )
    return errors


def check_structured_file(path: Path, text: str) -> list[str]:
    """Validate JSON and YAML files (YAML checked when PyYAML is available)."""
    suffix = path.suffix.lower()
    if suffix == ".json":
        try:
            json.loads(text)
        except json.JSONDecodeError as exc:
            return [f"{path}:{exc.lineno}: invalid JSON: {exc.msg}"]
    elif suffix in {".yml", ".yaml"}:
        try:
            import yaml  # type: ignore[import-untyped]
        except ImportError:
            return []
        try:
            yaml.safe_load(text)
        except yaml.YAMLError as exc:
            return [f"{path}: invalid YAML: {exc}"]
    return []


def main() -> int:
    root = Path.cwd()
    errors: list[str] = []
    checked = 0

    for path in iter_repo_files(root):
        if path.suffix.lower() not in TEXT_EXTENSIONS:
            continue
        rel = path.relative_to(root)
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            errors.append(f"{rel}: file is not valid UTF-8")
            continue

        checked += 1
        errors.extend(check_conflict_markers(rel, text))
        if path.suffix.lower() == ".py":
            errors.extend(check_python_ast(rel, text))
        errors.extend(check_structured_file(rel, text))

    if errors:
        print("Quality check failed:")
        for err in errors:
            print(f"  - {err}")
        return 1

    print(f"Quality check passed across {checked} text/config/code file(s).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
