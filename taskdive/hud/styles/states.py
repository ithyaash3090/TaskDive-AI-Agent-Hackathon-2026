"""Visual state mappings for the native PyQt5 Spotlight HUD."""

from __future__ import annotations

from typing import Final

from taskdive.hud.styles.tokens import QSS_TOKENS
from taskdive.schemas import AgentState

HUD_VISUAL_STATES: Final[tuple[str, ...]] = (
    "listening",
    "grounding",
    "executing",
    "interrupted",
)

HUD_STATE_TOKENS: Final[dict[str, dict[str, str]]] = {
    "listening": {
        "label": "Listening",
        "border": QSS_TOKENS["accent"],
        "fg": QSS_TOKENS["accent"],
        "bg": QSS_TOKENS["tint"],
    },
    "grounding": {
        "label": "Grounding",
        "border": QSS_TOKENS["change"],
        "fg": QSS_TOKENS["change"],
        "bg": QSS_TOKENS["change-bg"],
    },
    "executing": {
        "label": "Executing",
        "border": QSS_TOKENS["accent"],
        "fg": QSS_TOKENS["accent"],
        "bg": QSS_TOKENS["tint"],
    },
    "interrupted": {
        "label": "Interrupted",
        "border": QSS_TOKENS["commit"],
        "fg": QSS_TOKENS["commit"],
        "bg": QSS_TOKENS["commit-bg"],
    },
}

_AGENT_TO_HUD_STATE: Final[dict[AgentState, str]] = {
    AgentState.IDLE: "listening",
    AgentState.COMPLETED: "listening",
    AgentState.CAPTURING: "grounding",
    AgentState.GROUNDING: "grounding",
    AgentState.EXECUTING: "executing",
    AgentState.VERIFYING: "executing",
    AgentState.AWAITING_APPROVAL: "interrupted",
    AgentState.RECOVERING: "interrupted",
    AgentState.INTERRUPTED: "interrupted",
    AgentState.FAILED: "interrupted",
}


def map_agent_state_to_hud_state(state: AgentState | str) -> str:
    """Map an AgentState lifecycle value to a visual HUD state."""
    if isinstance(state, str):
        try:
            state = AgentState(state)
        except ValueError:
            return "listening"
    return _AGENT_TO_HUD_STATE.get(state, "listening")
