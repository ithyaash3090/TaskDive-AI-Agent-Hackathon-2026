"""Check the same role pairs used by the offline specimens."""

import re
from pathlib import Path

import pytest

DESIGN = Path(__file__).resolve().parents[1] / "web" / "static" / "design"
TOKENS = (DESIGN / "tokens.css").read_text(encoding="utf-8")
COLORS = dict(re.findall(r"--([\w-]+): #([0-9a-f]{6});", TOKENS))


def luminance(role):
    def linear(offset):
        channel = int(COLORS[role][offset : offset + 2], 16) / 255
        if channel <= 0.04045:
            return channel / 12.92
        return ((channel + 0.055) / 1.055) ** 2.4

    return 0.2126 * linear(0) + 0.7152 * linear(2) + 0.0722 * linear(4)


@pytest.mark.parametrize(
    "foreground,background",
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
        ("ink", "commit-bg"),
        ("ink", "read-bg"),
        ("commit", "surface"),
    ],
)
def test_text_contrast(foreground, background):
    low, high = sorted(map(luminance, (foreground, background)))
    assert (high + 0.05) / (low + 0.05) >= 4.5


def test_design_tokens_resolve():
    defined = set(re.findall(r"--([\w-]+):", TOKENS))
    for sheet in DESIGN.glob("*.css"):
        used = set(re.findall(r"var\(--([\w-]+)", sheet.read_text(encoding="utf-8")))
        assert not used - defined, sheet


def test_specimen_covers_policy_vocabulary():
    preview = (DESIGN.parents[1] / "prototypes/design.html").read_text(encoding="utf-8")
    sheet = (DESIGN / "ui.css").read_text(encoding="utf-8")
    for risk in ("SAFE_READ", "REVERSIBLE_UI", "EXTERNAL_COMMIT"):
        attribute = f'data-risk="{risk}"'
        assert attribute in sheet and attribute in preview
