"""Zero-egress static guard for TaskDive runtime modules."""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

FORBIDDEN_CLOUD_PACKAGES = {
    "openai",
    "anthropic",
    "cohere",
    "groq",
    "together",
    "replicate",
    "mistralai",
    "vertexai",
    "boto3",
    "botocore",
    "sentry_sdk",
    "posthog",
    "mixpanel",
    "amplitude",
}

FORBIDDEN_CLOUD_PREFIXES = (
    "google.generativeai",
    "google.genai",
    "azure.ai",
)

ALLOWED_LOOPBACK_HOSTS = (
    "127.0.0.1",
    "localhost",
    "[::1]",
    "0.0.0.0",
)

URL_RE = re.compile(r"https?://([^\s/'\":]+)", re.IGNORECASE)


def docstring_node_ids(tree: ast.AST) -> set[int]:
    """Collect AST node IDs for module/class/function docstrings."""
    ids: set[int] = set()
    for node in ast.walk(tree):
        if (
            isinstance(
                node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
            )
            and node.body
            and isinstance(node.body[0], ast.Expr)
            and isinstance(node.body[0].value, ast.Constant)
            and isinstance(node.body[0].value.value, str)
        ):
            ids.add(id(node.body[0].value))
    return ids


def is_forbidden_module(module_name: str) -> bool:
    """Return True if the imported module matches a cloud AI or telemetry SDK."""
    top = module_name.split(".")[0]
    if top in FORBIDDEN_CLOUD_PACKAGES:
        return True
    return any(
        module_name == p or module_name.startswith(f"{p}.")
        for p in FORBIDDEN_CLOUD_PREFIXES
    )


def scan_python_file(path: Path, check_urls: bool) -> list[str]:
    """Scan a Python file for forbidden cloud imports and non-loopback URLs."""
    text = path.read_text(encoding="utf-8")
    tree = ast.parse(text, filename=str(path))
    doc_ids = docstring_node_ids(tree)
    violations: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if is_forbidden_module(alias.name):
                    violations.append(
                        f"{path}:{node.lineno}: forbidden cloud import '{alias.name}'"
                    )
        elif (
            isinstance(node, ast.ImportFrom)
            and node.module
            and is_forbidden_module(node.module)
        ):
            violations.append(
                f"{path}:{node.lineno}: forbidden cloud import '{node.module}'"
            )
        elif (
            check_urls
            and isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and id(node) not in doc_ids
        ):
            for match in URL_RE.finditer(node.value):
                host = match.group(1).lower()
                if host not in ALLOWED_LOOPBACK_HOSTS:
                    violations.append(
                        f"{path}:{node.lineno}: non-loopback host '{host}' in runtime"
                    )
    return violations


def main() -> int:
    root = Path.cwd()
    scan_targets = [("taskdive", True), ("web", False)]
    files_scanned = 0
    violations: list[str] = []

    for folder, check_urls in scan_targets:
        target_dir = root / folder
        if not target_dir.is_dir():
            continue
        for py_file in sorted(target_dir.rglob("*.py")):
            if "__pycache__" in py_file.parts:
                continue
            files_scanned += 1
            violations.extend(scan_python_file(py_file.relative_to(root), check_urls))

    if violations:
        print("Zero-Egress Guard failed:")
        for item in violations:
            print(f"  - {item}")
        return 1

    print(f"Zero-Egress Guard passed ({files_scanned} runtime module(s) checked).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
