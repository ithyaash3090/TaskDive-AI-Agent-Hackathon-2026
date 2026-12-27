"""Verify static GitHub Pages export script builds self-contained pages."""

from pathlib import Path

from scripts.build_pages import build_pages


def test_build_pages_generates_relative_assets_and_workflows_route(tmp_path: Path):
    out = build_pages(tmp_path / "_site")
    index_html = (out / "index.html").read_text(encoding="utf-8")
    workflows_html = (out / "workflows" / "index.html").read_text(encoding="utf-8")

    assert (out / ".nojekyll").is_file()
    assert (out / "static" / "workspace" / "app.js").is_file()
    assert (out / "static" / "workspace" / "app.css").is_file()
    assert (out / "static" / "workspace" / "mark.svg").is_file()
    assert '"/static/' not in index_html
    assert '"./static/workspace/app.js' in index_html
    assert '"/static/' not in workflows_html
    assert '"../static/workspace/app.js' in workflows_html
