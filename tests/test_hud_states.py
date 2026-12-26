"""Unit tests for Spotlight HUD visual states (listening, grounding, executing, interrupted)."""

from __future__ import annotations

import re

import pytest

from taskdive.hud.styles import (
    HUD_STATE_TOKENS,
    HUD_VISUAL_STATES,
    load_hud_stylesheet,
    map_agent_state_to_hud_state,
)
from taskdive.schemas import AgentState
from web.scaffolding import STATIC_DIR, TEMPLATES_DIR, create_templates

HUD_STATES_CSS = (STATIC_DIR / "css" / "hud-states.css").read_text(encoding="utf-8")
TOKENS_CSS = (STATIC_DIR / "css" / "tokens.css").read_text(encoding="utf-8")


def test_hud_states_css_variables_resolve_in_tokens() -> None:
    """Ensure every CSS variable used in hud-states.css is defined in tokens.css."""
    defined = set(re.findall(r"--([\w-]+):", TOKENS_CSS))
    used = set(re.findall(r"var\(--([\w-]+)", HUD_STATES_CSS))
    assert not (used - defined), f"Undefined CSS vars in hud-states.css: {used - defined}"


def test_hud_states_css_covers_all_states_and_transitions() -> None:
    """Verify listening, grounding, executing, interrupted styles and reduced motion."""
    for state in HUD_VISUAL_STATES:
        assert f'data-hud-state="{state}"' in HUD_STATES_CSS
    assert "transition:" in HUD_STATES_CSS
    assert "@keyframes hud-pulse" in HUD_STATES_CSS
    assert "@keyframes hud-scan" in HUD_STATES_CSS
    assert "@keyframes hud-indeterminate" in HUD_STATES_CSS
    assert "prefers-reduced-motion: reduce" in HUD_STATES_CSS


@pytest.mark.parametrize("state", HUD_VISUAL_STATES)
def test_spotlight_hud_partial_renders_each_state(state: str) -> None:
    """Verify spotlight_hud.html renders each visual state with local-only assets."""
    templates = create_templates()
    html = templates.env.get_template("partials/spotlight_hud.html").render(
        hud_state=state,
        egress_telemetry=True,
        egress_kb=0,
        hud_steps=[
            {"label": "Read invoice", "current": state == "grounding"},
            {"label": "Enter total", "current": state == "executing"},
        ],
    )
    assert f'data-hud-state="{state}"' in html
    assert f'data-state="{state}"' in html
    assert f"status-{state}.svg" in html
    assert "0 KB Cloud Egress" in html
    assert "http://" not in html.lower()
    assert "https://" not in html.lower()
    assert (TEMPLATES_DIR / "partials" / "spotlight_hud.html").is_file()


def test_hud_states_js_stays_local_and_defines_all_states() -> None:
    """Verify hud-states.js contains all 4 states and zero external URLs."""
    js = (STATIC_DIR / "js" / "hud-states.js").read_text(encoding="utf-8")
    for state in HUD_VISUAL_STATES:
        assert state in js
    assert "http://" not in js.lower()
    assert "https://" not in js.lower()


@pytest.mark.parametrize(
    ("agent_state", "expected_hud_state"),
    [
        (AgentState.IDLE, "listening"),
        (AgentState.COMPLETED, "listening"),
        (AgentState.CAPTURING, "grounding"),
        (AgentState.GROUNDING, "grounding"),
        (AgentState.EXECUTING, "executing"),
        (AgentState.VERIFYING, "executing"),
        (AgentState.AWAITING_APPROVAL, "interrupted"),
        (AgentState.RECOVERING, "interrupted"),
        (AgentState.INTERRUPTED, "interrupted"),
        (AgentState.FAILED, "interrupted"),
    ],
)
def test_agent_state_maps_to_hud_visual_state(
    agent_state: AgentState, expected_hud_state: str
) -> None:
    """Verify every AgentState maps deterministically to one of the 4 HUD states."""
    mapped = map_agent_state_to_hud_state(agent_state)
    assert mapped == expected_hud_state
    assert mapped in HUD_STATE_TOKENS


def test_qss_covers_all_spotlight_hud_states() -> None:
    """Verify hud.qss styles QFrame#SpotlightHud for all 4 HUD visual states."""
    qss = load_hud_stylesheet()
    for state in HUD_VISUAL_STATES:
        assert f'QFrame#SpotlightHud[hudState="{state}"]' in qss
