"""Base Jinja2 template environment and static asset scaffolding for TaskDive web UI."""

from __future__ import annotations

from pathlib import Path
from typing import Final

from fastapi.templating import Jinja2Templates

WEB_ROOT: Final[Path] = Path(__file__).resolve().parent
TEMPLATES_DIR: Final[Path] = WEB_ROOT / "templates"
STATIC_DIR: Final[Path] = WEB_ROOT / "static"

NAV_ITEMS: Final[tuple[dict[str, str], ...]] = (
    {
        "slug": "workflows",
        "label": "Workflows",
        "href": "/workflows",
        "icon": "status-executing",
    },
    {
        "slug": "audit",
        "label": "Audit inspector",
        "href": "/audit",
        "icon": "privacy-enclave",
    },
    {
        "slug": "sandbox",
        "label": "Judge replay",
        "href": "/sandbox",
        "icon": "status-grounding",
    },
)

RISK_LABELS: Final[dict[str, str]] = {
    "SAFE_READ": "Read only",
    "REVERSIBLE_UI": "Reversible",
    "EXTERNAL_COMMIT": "Approval required",
}


def create_templates(directory: Path | None = None) -> Jinja2Templates:
    """Create a Jinja2Templates instance configured with TaskDive shell defaults."""
    templates = Jinja2Templates(directory=directory or TEMPLATES_DIR)
    templates.env.globals["nav_items"] = NAV_ITEMS
    templates.env.globals["risk_labels"] = RISK_LABELS
    return templates
