"""Unit tests for TaskDive CSS/QSS design tokens, risk-tier badges, and SVG icons."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from taskdive.hud.styles import (
    QSS_TOKENS,
    RISK_BADGE_STYLES,
    load_hud_stylesheet,
    render_qss,
)

ROOT = Path(__file__).resolve().parents[1]
CSS_DIR = ROOT / "web" / "static" / "css"
ICONS_DIR = ROOT / "web" / "static" / "assets" / "icons"

TOKENS_CSS = (CSS_DIR / "tokens.css").read_text(encoding="utf-8")
BADGES_CSS = (CSS_DIR / "badges.css").read_text(encoding="utf-8")
CSS_HEX_COLORS = dict(re.findall(r"--([\w-]+):\s*#([0-9a-fA-F]{6});", TOKENS_CSS))

EXPECTED_RISK_TIERS = ("SAFE_READ", "REVERSIBLE_UI", "EXTERNAL_COMMIT")
EXPECTED_HUD_STATES = (
    "listening",
    "grounding",
    "executing",
    "interrupted",
    "verified",
    "error",
)
EXPECTED_ICONS = (
    "risk-safe-read.svg",
    "risk-reversible-ui.svg",
    "risk-external-commit.svg",
    "status-listening.svg",
    "status-grounding.svg",
    "status-executing.svg",
    "status-interrupted.svg",
    "status-verified.svg",
    "status-error.svg",
    "egress-zero.svg",
    "tier-uia.svg",
    "tier-vlm.svg",
    "privacy-enclave.svg",
)


def _relative_luminance(hex_rgb: str) -> float:
    def linear(offset: int) -> float:
        channel = int(hex_rgb[offset : offset + 2], 16) / 255
        if channel <= 0.04045:
            return channel / 12.92
        return ((channel + 0.055) / 1.055) ** 2.4

    return 0.2126 * linear(0) + 0.7152 * linear(2) + 0.0722 * linear(4)


@pytest.mark.parametrize(
    ("foreground", "background"),
    [
        ("ink", "canvas"),
        ("muted", "surface"),
        ("muted", "inset"),
        ("accent", "surface"),
        ("accent", "tint"),
        ("surface", "accent-hover"),
        ("read", "read-bg"),
        ("change", "change-bg"),
        ("commit", "commit-bg"),
        ("danger", "danger-bg"),
    ],
)
def test_css_text_contrast_wcag_aa(foreground: str, background: str) -> None:
    """Ensure all foreground/background token pairs meet >= 4.5:1 contrast."""
    lum_a = _relative_luminance(CSS_HEX_COLORS[foreground])
    lum_b = _relative_luminance(CSS_HEX_COLORS[background])
    low, high = min(lum_a, lum_b), max(lum_a, lum_b)
    assert (high + 0.05) / (low + 0.05) >= 4.5


def test_css_variables_resolve_cleanly() -> None:
    """Verify every var(--token) referenced in CSS files is defined in tokens.css."""
    defined = set(re.findall(r"--([\w-]+):", TOKENS_CSS))
    for sheet in CSS_DIR.glob("*.css"):
        used = set(re.findall(r"var\(--([\w-]+)", sheet.read_text(encoding="utf-8")))
        assert not (used - defined), f"Undefined CSS tokens in {sheet.name}: {used - defined}"


def test_badges_css_covers_risk_and_hud_states() -> None:
    """Verify risk-tier and HUD execution state selectors are styled in badges.css."""
    for risk in EXPECTED_RISK_TIERS:
        assert f'data-risk="{risk}"' in BADGES_CSS
    for state in EXPECTED_HUD_STATES:
        assert f'data-state="{state}"' in BADGES_CSS
    assert ".badge--egress-zero" in BADGES_CSS
    assert ".badge--tier-uia" in BADGES_CSS
    assert ".badge--tier-vlm" in BADGES_CSS


def test_qss_tokens_match_css_palette() -> None:
    """Verify QSS_TOKENS hex colors match CSS_HEX_COLORS 1:1."""
    for role, hex_digits in CSS_HEX_COLORS.items():
        assert role in QSS_TOKENS, f"Missing '{role}' in QSS_TOKENS"
        assert QSS_TOKENS[role].lower() == f"#{hex_digits.lower()}"


def test_hud_qss_stylesheet_and_renderer() -> None:
    """Verify hud.qss covers all risk tiers, HUD states, and render_qss works."""
    qss = load_hud_stylesheet()
    for risk in EXPECTED_RISK_TIERS:
        assert f'risk="{risk}"' in qss
        assert risk in RISK_BADGE_STYLES
    for state in EXPECTED_HUD_STATES:
        assert f'hudState="{state}"' in qss
    assert "#ZeroEgressBadge" in qss

    sample = "QLabel { color: {{ink}}; background-color: {{surface}}; }"
    rendered = render_qss(sample)
    assert "{{" not in rendered
    assert "#171d30" in rendered
    assert "#ffffff" in rendered


def test_svg_icon_pack_valid_and_zero_egress() -> None:
    """Verify all expected SVG icons exist, parse as valid XML, and stay local."""
    for icon_name in EXPECTED_ICONS:
        icon_path = ICONS_DIR / icon_name
        assert icon_path.is_file(), f"Missing icon asset: {icon_name}"
        raw = icon_path.read_text(encoding="utf-8")
        scrubbed = raw.lower().replace("http://www.w3.org/2000/svg", "")
        assert "http://" not in scrubbed
        assert "https://" not in scrubbed
        root = ET.fromstring(raw)
        assert root.tag.endswith("svg")
        assert "viewBox" in root.attrib
