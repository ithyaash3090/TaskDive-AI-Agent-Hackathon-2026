"""Unit tests for base Jinja2 templates, navigation shell, and web static scaffolding."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from web.scaffolding import (
    NAV_ITEMS,
    RISK_LABELS,
    STATIC_DIR,
    TEMPLATES_DIR,
    create_templates,
)

SHELL_TEMPLATES = (
    TEMPLATES_DIR / "base.html",
    TEMPLATES_DIR / "partials" / "nav_shell.html",
    TEMPLATES_DIR / "partials" / "macros.html",
    TEMPLATES_DIR / "errors" / "not_found.html",
)


def test_scaffolding_directories_and_assets_exist() -> None:
    """Verify required template, CSS, JS, and icon directories exist under web/."""
    assert TEMPLATES_DIR.is_dir()
    assert STATIC_DIR.is_dir()
    assert (STATIC_DIR / "css" / "tokens.css").is_file()
    assert (STATIC_DIR / "css" / "badges.css").is_file()
    assert (STATIC_DIR / "css" / "shell.css").is_file()
    assert (STATIC_DIR / "js" / "shell.js").is_file()
    for path in SHELL_TEMPLATES:
        assert path.is_file(), f"Missing template: {path}"


def test_shell_css_variables_resolve_in_tokens_css() -> None:
    """Ensure every CSS variable used in shell.css is defined in tokens.css."""
    tokens_css = (STATIC_DIR / "css" / "tokens.css").read_text(encoding="utf-8")
    shell_css = (STATIC_DIR / "css" / "shell.css").read_text(encoding="utf-8")
    defined = set(re.findall(r"--([\w-]+):", tokens_css))
    used = set(re.findall(r"var\(--([\w-]+)", shell_css))
    assert not (used - defined), f"Undefined CSS variables in shell.css: {used - defined}"


@pytest.mark.parametrize("active_slug", [item["slug"] for item in NAV_ITEMS])
def test_base_template_renders_nav_shell_and_active_state(active_slug: str) -> None:
    """Verify base.html renders the navigation shell and marks active_nav."""
    templates = create_templates()
    html = templates.env.get_template("base.html").render(
        active_nav=active_slug,
        egress_telemetry=True,
        egress_kb=0,
    )
    assert 'class="app-shell"' in html
    assert 'class="skip-link"' in html
    assert "0 KB Cloud Egress" in html
    assert f'data-nav="{active_slug}"' in html
    assert 'aria-current="page"' in html
    for item in NAV_ITEMS:
        assert item["href"] in html
        assert item["label"] in html


def test_not_found_template_extends_base() -> None:
    """Verify errors/not_found.html extends base.html and renders error badge."""
    templates = create_templates()
    html = templates.env.get_template("errors/not_found.html").render(active_nav="")
    assert "View not found" in html
    assert 'data-state="error"' in html
    assert "404" in html


def test_jinja_macros_render_risk_state_and_egress_badges() -> None:
    """Verify macros.html renders risk_badge, state_badge, and egress_badge."""
    templates = create_templates()
    template = templates.env.from_string(
        '{% from "partials/macros.html" import risk_badge, state_badge, egress_badge %}'
        '{{ risk_badge("SAFE_READ") }}'
        '{{ risk_badge("REVERSIBLE_UI") }}'
        '{{ risk_badge("EXTERNAL_COMMIT") }}'
        '{{ state_badge("verified", "Verified") }}'
        "{{ egress_badge(measured_kb=0, telemetry_available=True) }}"
    )
    rendered = template.render()
    for risk, label in RISK_LABELS.items():
        assert f'data-risk="{risk}"' in rendered
        assert label in rendered
    assert 'data-state="verified"' in rendered
    assert "badge--egress-zero" in rendered
    assert "egress-zero.svg" in rendered


def test_shell_templates_and_assets_stay_local_with_valid_static_paths() -> None:
    """Verify zero external URLs and that all /static/ references exist on disk."""
    files_to_scan: list[Path] = [
        *SHELL_TEMPLATES,
        STATIC_DIR / "css" / "shell.css",
        STATIC_DIR / "js" / "shell.js",
    ]
    for path in files_to_scan:
        content = path.read_text(encoding="utf-8")
        lowered = content.lower()
        assert "http://" not in lowered, f"External http:// URL in {path}"
        assert "https://" not in lowered, f"External https:// URL in {path}"

        for rel_asset in re.findall(r"/static/([a-zA-Z0-9_./-]+\.(?:css|js|svg))", content):
            asset_path = STATIC_DIR / rel_asset
            assert asset_path.is_file(), f"Missing static asset '{rel_asset}' referenced in {path}"
