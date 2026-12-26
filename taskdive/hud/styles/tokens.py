"""Qt Style Sheet (QSS) design token variables aligned with web/static/css/tokens.css."""

from __future__ import annotations

from pathlib import Path

QSS_TOKENS: dict[str, str] = {
    # Surfaces
    "canvas": "#f6f7fa",
    "surface": "#ffffff",
    "inset": "#eff1f6",
    "hud-fill": "rgba(255, 255, 255, 240)",
    # Ink & Borders
    "ink": "#171d30",
    "muted": "#586278",
    "line": "#dde1ea",
    "control": "#798398",
    # Interactive Actions
    "accent": "#4247da",
    "accent-hover": "#3338b9",
    "tint": "#edeeff",
    # Risk Tiers (Policy Vocabulary)
    "read": "#086650",
    "read-bg": "#dcf7ec",
    "change": "#2d50ac",
    "change-bg": "#e7efff",
    "commit": "#943b0b",
    "commit-bg": "#ffeed9",
    # Danger / Validation Error
    "danger": "#b02843",
    "danger-bg": "#ffedf0",
    # AR Highlight
    "ar-highlight": "#4247da",
    "ar-glow": "rgba(66, 71, 218, 46)",
    # Typography
    "sans": '"Segoe UI Variable Text", "Segoe UI", sans-serif',
    "mono": '"Cascadia Mono", Consolas, monospace',
    "caption": "12px",
    "body": "14px",
    "lead": "16px",
    "heading": "18px",
    # Spacing & Radii
    "space-1": "4px",
    "space-2": "8px",
    "space-3": "12px",
    "space-4": "16px",
    "space-6": "24px",
    "space-8": "32px",
    "r-control": "8px",
    "r-panel": "14px",
    "r-hud": "20px",
}

RISK_BADGE_STYLES: dict[str, dict[str, str]] = {
    "SAFE_READ": {
        "shape": "circle",
        "label": "Read only",
        "fg": QSS_TOKENS["read"],
        "bg": QSS_TOKENS["read-bg"],
    },
    "REVERSIBLE_UI": {
        "shape": "square",
        "label": "Reversible",
        "fg": QSS_TOKENS["change"],
        "bg": QSS_TOKENS["change-bg"],
    },
    "EXTERNAL_COMMIT": {
        "shape": "diamond",
        "label": "Approval required",
        "fg": QSS_TOKENS["commit"],
        "bg": QSS_TOKENS["commit-bg"],
    },
}


def render_qss(template: str, tokens: dict[str, str] | None = None) -> str:
    """Substitute {{token}} placeholders in a QSS template string."""
    palette = tokens or QSS_TOKENS
    rendered = template
    for key, value in palette.items():
        rendered = rendered.replace(f"{{{{{key}}}}}", value)
    return rendered


def load_hud_stylesheet() -> str:
    """Load and return the default TaskDive HUD QSS stylesheet."""
    qss_path = Path(__file__).resolve().parent / "hud.qss"
    return qss_path.read_text(encoding="utf-8")
