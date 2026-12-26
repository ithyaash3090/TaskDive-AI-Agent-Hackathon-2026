"""Direct operator commands for the live HUD. Never approve a generated plan wholesale."""

from __future__ import annotations

import re

from taskdive.agents.desktop_language import NON_REQUEST, POLITE
from taskdive.config import GuardConfig
from taskdive.guard.policy import PolicyGate, PolicyGateDecision
from taskdive.schemas import PlannedStep, RiskTier


class DesktopCommandGate(PolicyGate):
    """Run directly requested actions, fail closed on unrelated vision suggestions."""

    def __init__(self, command, *, bus=None, in_app=False):
        super().__init__(config=GuardConfig(require_hitl_for_commit=False), bus=bus)
        self.request = POLITE.sub("", command.strip()).casefold().rstrip(" .!?")
        self.in_app = in_app

    def evaluate(self, step: PlannedStep, run_id=None) -> PolicyGateDecision:
        result = super().evaluate(step, run_id)
        action = step.action_type.strip().casefold()
        if self.in_app and action not in {
            "click", "left_click", "press", "double_click", "right_click", "scroll"
        }:
            return result.model_copy(update={
                "allowed": False,
                "reason": "Couldn’t verify an action inside the requested app.",
            })
        if not result.allowed or result.risk_tier != RiskTier.EXTERNAL_COMMIT:
            return result
        label = step.target.name.strip().casefold() if step.target else ""
        # Screen text or a model-generated rationale must not authorize a new
        # operation. The operator must have named the actual control.
        allowed = False
        if label and action in {"click", "press", "submit", "left_click"}:
            allowed = bool(
                re.fullmatch(
                    rf"(?:(?:click|press|choose|tap) (?:the )?)?{re.escape(label)}(?: button)?",
                    self.request,
                )
            )
        elif action in {"type", "write", "input"} and step.sanitized_payload:
            allowed = self.request in {
                "type " + step.sanitized_payload.casefold(),
                "write " + step.sanitized_payload.casefold(),
            }
        if not allowed or NON_REQUEST.search(self.request):
            return result.model_copy(
                update={
                    "allowed": False,
                    "reason": "Action not verified against the desktop command.",
                }
            )
        return result
