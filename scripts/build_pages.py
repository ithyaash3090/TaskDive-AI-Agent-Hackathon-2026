"""Build static TaskDive Workflows assets for GitHub Pages deployment."""

from __future__ import annotations

import argparse
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "web"


def build_pages(output_dir: Path) -> Path:
    """Export the static TaskDive showcase with relative asset links."""
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    shutil.copytree(WEB_DIR / "static", output_dir / "static")

    template = (WEB_DIR / "templates" / "workspace.html").read_text(encoding="utf-8")
    root_html = template.replace('"/static/', '"./static/')
    (output_dir / "index.html").write_text(root_html, encoding="utf-8")

    workflows_dir = output_dir / "workflows"
    workflows_dir.mkdir(parents=True, exist_ok=True)
    (workflows_dir / "index.html").write_text(
        template.replace('"/static/', '"../static/'), encoding="utf-8"
    )
    (output_dir / ".nojekyll").write_text("", encoding="utf-8")
    return output_dir


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--out",
        default="_site",
        help="Destination folder for the generated static site (default: _site).",
    )
    args = parser.parse_args()
    dest = build_pages(Path(args.out))
    print(f"Built GitHub Pages site at {dest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
