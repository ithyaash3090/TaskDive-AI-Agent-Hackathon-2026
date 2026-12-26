"""Unit tests for Approval Pill risk-tier visuals, keycaps, and edit validation."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from web.scaffolding import STATIC_DIR, TEMPLATES_DIR, create_templates

ROOT = Path(__file__).resolve().parents[1]
APPROVAL_CSS = (STATIC_DIR / "css" / "approval-pill.css").read_text(encoding="utf-8")
TOKENS_CSS = (STATIC_DIR / "css" / "tokens.css").read_text(encoding="utf-8")
PILL_PY = (ROOT / "taskdive" / "hud" / "pill.py").read_text(encoding="utf-8")


def test_approval_pill_css_tokens_and_accessibility() -> None:
    """Verify approval-pill.css resolves tokens and covers all 3 risk tiers."""
    defined = set(re.findall(r"--([\w-]+):", TOKENS_CSS))
    used = set(re.findall(r"var\(--([\w-]+)", APPROVAL_CSS))
    assert not (used - defined), f"Undefined CSS vars in approval-pill.css: {used - defined}"
    for tier in ("SAFE_READ", "REVERSIBLE_UI", "EXTERNAL_COMMIT"):
        assert f'data-risk-tier="{tier}"' in APPROVAL_CSS
    for state in ("editing", "valid", "invalid"):
        assert f'data-validation="{state}"' in APPROVAL_CSS
    assert "prefers-reduced-motion: reduce" in APPROVAL_CSS
    assert "forced-colors: active" in APPROVAL_CSS


@pytest.mark.parametrize(
    ("tier", "expected_label"),
    [
        ("SAFE_READ", "Read only"),
        ("REVERSIBLE_UI", "Reversible"),
        ("EXTERNAL_COMMIT", "Approval required"),
    ],
)
def test_approval_pill_partial_renders_risk_tiers_and_keycaps(
    tier: str, expected_label: str
) -> None:
    """Verify approval_pill.html renders risk tier badges and Enter/Esc/E keycaps."""
    assert (TEMPLATES_DIR / "partials" / "approval_pill.html").is_file()
    templates = create_templates()
    html = templates.env.get_template("partials/approval_pill.html").render(
        risk_tier=tier,
        action_title="Send email -> Mail / Send",
        masked_payload="Reminder for [INVOICE_ID_1]",
        editing=False,
    )
    assert f'data-risk-tier="{tier}"' in html
    assert f'data-risk="{tier}"' in html
    assert expected_label in html
    assert ">Esc</kbd>" in html
    assert ">E</kbd>" in html
    assert ">Enter</kbd>" in html
    assert "http://" not in html.lower()
    assert "https://" not in html.lower()


@pytest.mark.parametrize(
    ("val_state", "expect_disabled"),
    [
        ("editing", True),
        ("invalid", True),
        ("valid", False),
    ],
)
def test_approval_pill_inline_edit_validation_states(
    val_state: str, expect_disabled: bool
) -> None:
    """Verify inline edit validation states and disabled approve gating."""
    templates = create_templates()
    html = templates.env.get_template("partials/approval_pill.html").render(
        risk_tier="EXTERNAL_COMMIT",
        masked_payload="Updated [INVOICE_ID_1]",
        editing=True,
        validation_state=val_state,
    )
    assert f'data-validation="{val_state}"' in html
    assert f"validation-indicator--{val_state}" in html
    assert ">Ctrl+Enter</kbd>" in html
    if val_state == "invalid":
        assert 'aria-invalid="true"' in html
        assert 'role="alert"' in html
    if expect_disabled:
        assert "disabled>" in html
    else:
        assert "disabled>" not in html


def test_native_approval_pill_qss_styles_risk_and_validation() -> None:
    """Verify native ApprovalPill QSS covers riskBadge and validationState selectors."""
    for tier in ("SAFE_READ", "REVERSIBLE_UI", "EXTERNAL_COMMIT"):
        assert f'QLabel#riskBadge[risk="{tier}"]' in PILL_PY
    for state in ("editing", "valid", "invalid"):
        assert f'QPlainTextEdit[validationState="{state}"]' in PILL_PY
    assert "QPushButton#primary:disabled" in PILL_PY
