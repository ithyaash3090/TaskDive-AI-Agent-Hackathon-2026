"""Action Risk Classifier and HITL Policy Gate for TaskDive."""

from __future__ import annotations

from collections.abc import Callable

from pydantic import BaseModel

from taskdive.agents.planner import classify_step_risk
from taskdive.bus import InMemoryEventBus
from taskdive.config import GuardConfig
from taskdive.schemas import (
    ApprovalDecision,
    EventTopic,
    ExecutionEvent,
    PlannedStep,
    RiskTier,
)

ApprovalHandler = Callable[[PlannedStep], ApprovalDecision]


class PolicyGateDecision(BaseModel):
    """Result of evaluating a PlannedStep against the Policy Gate."""

    step_id: str
    allowed: bool
    requires_approval: bool
    risk_tier: RiskTier
    reason: str = ""
    effective_payload: str | None = None


class ActionRiskClassifier:
    """Deterministic safety-floor risk classifier for PlannedStep actions."""

    def classify(self, step: PlannedStep) -> RiskTier:
        """Classify step into SAFE_READ, REVERSIBLE_UI, or EXTERNAL_COMMIT."""
        target_name = step.target.name if step.target is not None else ""
        model_risk = step.risk_tier.value if step.risk_tier is not None else None
        return classify_step_risk(
            action_type=step.action_type,
            intent=step.intent,
            target_name=target_name,
            model_risk=model_risk,
            payload=step.sanitized_payload,
        )


class PolicyGate:
    """Enforces risk gating and HITL approval checkpoints before execution."""

    def __init__(
        self,
        config: GuardConfig | None = None,
        classifier: ActionRiskClassifier | None = None,
        bus: InMemoryEventBus | None = None,
    ) -> None:
        self.config = config or GuardConfig()
        self.classifier = classifier or ActionRiskClassifier()
        self._bus = bus

    def _emit(
        self,
        topic: EventTopic,
        run_id: str | None,
        payload: dict[str, object],
    ) -> None:
        if self._bus is None or not run_id:
            return
        self._bus.publish(
            ExecutionEvent(
                topic=topic,
                run_id=run_id,
                source_agent="guard",
                payload=payload,
            )
        )

    def evaluate(
        self,
        step: PlannedStep,
        run_id: str | None = None,
    ) -> PolicyGateDecision:
        """Evaluate whether a step may execute immediately or requires HITL approval."""
        readiness_err = step.readiness_error()
        effective_tier = self.classifier.classify(step)

        if readiness_err is not None:
            return PolicyGateDecision(
                step_id=step.step_id,
                allowed=False,
                requires_approval=False,
                risk_tier=effective_tier,
                reason=readiness_err,
                effective_payload=step.sanitized_payload,
            )

        if (
            effective_tier == RiskTier.EXTERNAL_COMMIT
            and self.config.require_hitl_for_commit
        ):
            self._emit(
                EventTopic.APPROVAL_REQUESTED,
                run_id,
                {
                    "step_id": step.step_id,
                    "intent": step.intent,
                    "action_type": step.action_type,
                    "risk_tier": effective_tier.value,
                    "target": step.target.name if step.target else "",
                    "sanitized_payload": step.sanitized_payload,
                },
            )
            return PolicyGateDecision(
                step_id=step.step_id,
                allowed=False,
                requires_approval=True,
                risk_tier=effective_tier,
                reason="EXTERNAL_COMMIT requires HITL Approval Pill confirmation.",
                effective_payload=step.sanitized_payload,
            )

        return PolicyGateDecision(
            step_id=step.step_id,
            allowed=True,
            requires_approval=False,
            risk_tier=effective_tier,
            reason=f"Permitted under {effective_tier.value} policy.",
            effective_payload=step.sanitized_payload,
        )

    def apply_decision(
        self,
        step: PlannedStep,
        decision: ApprovalDecision,
        run_id: str | None = None,
    ) -> PolicyGateDecision:
        """Apply an operator ApprovalDecision to a gated step."""
        effective_tier = self.classifier.classify(step)

        if decision.step_id != step.step_id:
            return PolicyGateDecision(
                step_id=step.step_id,
                allowed=False,
                requires_approval=True,
                risk_tier=effective_tier,
                reason=(
                    f"ApprovalDecision step_id '{decision.step_id}' "
                    f"does not match '{step.step_id}'."
                ),
                effective_payload=step.sanitized_payload,
            )

        payload = step.sanitized_payload
        payload_edited = (
            decision.edited_payload is not None
            and decision.edited_payload != step.sanitized_payload
        )
        if payload_edited:
            if not self.config.allow_inline_edit:
                return PolicyGateDecision(
                    step_id=step.step_id,
                    allowed=False,
                    requires_approval=True,
                    risk_tier=effective_tier,
                    reason="Inline payload edits are disabled by GuardConfig.",
                    effective_payload=step.sanitized_payload,
                )
            payload = decision.edited_payload

        self._emit(
            EventTopic.APPROVAL_DECIDED,
            run_id,
            {
                "step_id": step.step_id,
                "approved": decision.approved,
                "edited": payload_edited,
                "requires_reapproval": decision.requires_reapproval,
                "reason": decision.reason or "",
            },
        )

        if not decision.approved:
            return PolicyGateDecision(
                step_id=step.step_id,
                allowed=False,
                requires_approval=False,
                risk_tier=effective_tier,
                reason=decision.reason or "Aborted by operator at Approval Pill.",
                effective_payload=payload,
            )

        if decision.requires_reapproval or (
            payload_edited and self.config.reapprove_on_target_or_payload_edit
        ):
            return PolicyGateDecision(
                step_id=step.step_id,
                allowed=False,
                requires_approval=True,
                risk_tier=effective_tier,
                reason="Payload edited; re-approval required before execution.",
                effective_payload=payload,
            )

        return PolicyGateDecision(
            step_id=step.step_id,
            allowed=True,
            requires_approval=False,
            risk_tier=effective_tier,
            reason=decision.reason or "Approved by operator.",
            effective_payload=payload,
        )

    def gate_step(
        self,
        step: PlannedStep,
        approval_handler: ApprovalHandler | None = None,
        run_id: str | None = None,
    ) -> PolicyGateDecision:
        """Evaluate step and, if HITL is required, run approval_handler (with edit re-approval)."""
        initial = self.evaluate(step, run_id=run_id)
        if initial.allowed or not initial.requires_approval or approval_handler is None:
            return initial

        current_step = step
        for _ in range(2):
            decision = approval_handler(current_step)
            outcome = self.apply_decision(current_step, decision, run_id=run_id)
            if outcome.allowed or not outcome.requires_approval:
                return outcome
            current_step = current_step.model_copy(
                update={"sanitized_payload": outcome.effective_payload}
            )

        return PolicyGateDecision(
            step_id=step.step_id,
            allowed=False,
            requires_approval=True,
            risk_tier=initial.risk_tier,
            reason="Exceeded inline-edit re-approval attempts.",
            effective_payload=current_step.sanitized_payload,
        )
