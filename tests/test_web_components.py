"""Unit tests for reusable web UI cards, step timeline pills, and egress badge."""

from __future__ import annotations

import re

import pytest

from web.scaffolding import STATIC_DIR, TEMPLATES_DIR, create_templates

COMPONENTS_CSS = (STATIC_DIR / "css" / "components.css").read_text(encoding="utf-8")
TOKENS_CSS = (STATIC_DIR / "css" / "tokens.css").read_text(encoding="utf-8")


def test_components_css_variables_resolve_and_include_accessibility() -> None:
    """Verify components.css tokens resolve and reduced-motion/forced-colors exist."""
    defined = set(re.findall(r"--([\w-]+):", TOKENS_CSS))
    used = set(re.findall(r"var\(--([\w-]+)", COMPONENTS_CSS))
    assert not (used - defined), f"Undefined CSS vars in components.css: {used - defined}"
    assert ".ui-card" in COMPONENTS_CSS
    assert ".timeline-pills" in COMPONENTS_CSS
    assert "prefers-reduced-motion: reduce" in COMPONENTS_CSS
    assert "forced-colors: active" in COMPONENTS_CSS


def test_ui_card_macro_renders_static_and_interactive_variants() -> None:
    """Verify ui_card renders both <article> and interactive <a href> variants."""
    templates = create_templates()
    tmpl = templates.env.from_string(
        '{% from "partials/components.html" import ui_card %}'
        '{% call ui_card("Static Card", eyebrow="Audit", subtitle="Details", risk_tier="SAFE_READ") %}'
        "<p>Body content</p>"
        "{% endcall %}"
        '{{ ui_card("Linked Card", href="/audit?run=invoice", risk_tier="EXTERNAL_COMMIT") }}'
    )
    html = tmpl.render()
    assert "<article" in html
    assert "Static Card" in html
    assert "Body content" in html
    assert 'data-risk="SAFE_READ"' in html
    assert '<a\n  class="ui-card ui-card--interactive"' in html or "ui-card--interactive" in html
    assert 'href="/audit?run=invoice"' in html
    assert 'data-risk="EXTERNAL_COMMIT"' in html


def test_step_timeline_pills_render_states_and_current_step() -> None:
    """Verify step_timeline_pills renders numbered pills, states, and aria-current."""
    templates = create_templates()
    tmpl = templates.env.from_string(
        '{% from "partials/components.html" import step_timeline_pills %}'
        "{{ step_timeline_pills(steps, current_step=2) }}"
    )
    html = tmpl.render(
        steps=[
            {"label": "Read PDF", "state": "completed", "href": "/audit?step=1"},
            {"label": "Ground ERP", "state": "active", "href": "/audit?step=2"},
            {"label": "Approve", "state": "blocked"},
            {"label": "Submit", "state": "pending"},
        ]
    )
    assert 'class="timeline-pills"' in html
    assert 'data-step-state="completed"' in html
    assert 'data-step-state="active"' in html
    assert 'data-step-state="blocked"' in html
    assert 'data-step-state="pending"' in html
    assert 'aria-current="step"' in html
    assert 'href="/audit?step=1"' in html


@pytest.mark.parametrize(
    ("measured_kb", "telemetry_available", "expected_attr", "expected_text"),
    [
        (None, False, 'data-egress="unmeasured"', "Egress unmeasured"),
        (0, False, 'data-egress="unmeasured"', "Egress unmeasured"),
        (0, True, 'data-egress="verified"', "0 KB Cloud Egress"),
        (12, True, 'data-egress="alert"', "12 KB Cloud Egress"),
    ],
)
def test_egress_badge_accurately_represents_telemetry(
    measured_kb: int | None,
    telemetry_available: bool,
    expected_attr: str,
    expected_text: str,
) -> None:
    """Ensure egress_badge never falsely claims 0 KB without telemetry."""
    templates = create_templates()
    tmpl = templates.env.from_string(
        '{% from "partials/macros.html" import egress_badge %}'
        "{{ egress_badge(measured_kb=kb, telemetry_available=avail) }}"
    )
    html = tmpl.render(kb=measured_kb, avail=telemetry_available)
    assert expected_attr in html
    assert expected_text in html
    if not telemetry_available:
        assert "0 KB Cloud Egress" not in html


def test_components_showcase_template_renders_cleanly_and_locally() -> None:
    """Verify components.html renders cleanly with zero external URLs."""
    assert (TEMPLATES_DIR / "components.html").is_file()
    templates = create_templates()
    html = templates.env.get_template("components.html").render(active_nav="")
    assert "Reusable Web Components" in html
    assert "/static/css/components.css" in html
    assert "Egress unmeasured" in html
    assert "http://" not in html.lower()
    assert "https://" not in html.lower()
