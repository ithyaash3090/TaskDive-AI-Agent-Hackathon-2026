"""Mid-flight Esc interrupt handling and live plan steering over current UI state."""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from enum import StrEnum
from uuid import uuid4

from pydantic import BaseModel, Field

from taskdive.agents.planner import CompiledPlan, PlannerAgent
from taskdive.agents.risk_summary import (
    StepAnnotation,
    annotate_step,
    build_approval_event,
)
from taskdive.bus import InMemoryEventBus
from taskdive.enclave.enclave import PIIEnclave
from taskdive.hud.approval import edit_error
from taskdive.schemas import (
    AgentState,
    ApprovalDecision,
    EventTopic,
    ExecutionEvent,
    PlannedStep,
    UIElementNode,
)


class InterruptReason(StrEnum):
    """Causes that pause, abort, or steer a running TaskDive plan."""

    USER_ESC = "USER_ESC"
    ABORT_DECISION = "ABORT_DECISION"
    INLINE_EDIT = "INLINE_EDIT"
    TARGET_CHANGED = "TARGET_CHANGED"
    EGRESS_ABORT = "EGRESS_ABORT"


class SteeringAction(StrEnum):
    """Control-flow outcome after an interrupt, edit, or approval event."""

    CONTINUE = "CONTINUE"
    HALTED = "HALTED"
    REAPPROVAL_REQUESTED = "REAPPROVAL_REQUESTED"
    REPLANNED = "REPLANNED"


class SteeringOutcome(BaseModel):
    """Structured result emitted by RunController on interrupt or steering."""

    run_id: str
    action: SteeringAction
    reason: InterruptReason | None = None
    active_step: PlannedStep | None = None
    remaining_steps: list[PlannedStep] = Field(default_factory=list)
    annotations: list[StepAnnotation] = Field(default_factory=list)
    next_request_id: str | None = None
    compiled_plan: CompiledPlan | None = None
    detail: str = ""


class RunController:
    """Tracks mid-flight Esc interrupts and steers aborted or edited plans."""

    def __init__(
        self,
        planner: PlannerAgent,
        bus: InMemoryEventBus | None = None,
        enclave: PIIEnclave | None = None,
    ) -> None:
        self.planner = planner
        self.bus = bus
        self.enclave = enclave or planner.enclave
        self._lock = threading.RLock()
        self._interrupt_flags: dict[str, threading.Event] = {}
        self._reasons: dict[str, InterruptReason] = {}
        self._unsubscribers: list[Callable[[], None]] = []

        if self.bus is not None:
            self._unsubscribers.append(
                self.bus.subscribe(EventTopic.AGENT_STATE_CHANGED, self._on_bus_event)
            )
            self._unsubscribers.append(
                self.bus.subscribe(EventTopic.EGRESS_ALERT, self._on_bus_event)
            )

    def __enter__(self) -> RunController:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Unsubscribe from bus listeners cleanly."""
        while self._unsubscribers:
            unsub = self._unsubscribers.pop()
            unsub()

    def _on_bus_event(self, event: ExecutionEvent) -> None:
        if event.topic == EventTopic.EGRESS_ALERT:
            self._mark_interrupted(event.run_id, InterruptReason.EGRESS_ABORT)
            return
        if event.topic == EventTopic.AGENT_STATE_CHANGED:
            raw_state = event.payload.get("state")
            if raw_state == AgentState.INTERRUPTED.value:
                self._mark_interrupted(event.run_id, InterruptReason.USER_ESC)

    def _mark_interrupted(self, run_id: str, reason: InterruptReason) -> None:
        with self._lock:
            flag = self._interrupt_flags.setdefault(run_id, threading.Event())
            flag.set()
            self._reasons[run_id] = reason

    def begin_run(self, run_id: str) -> None:
        """Initialize or reset interrupt tracking for run_id."""
        with self._lock:
            flag = self._interrupt_flags.setdefault(run_id, threading.Event())
            flag.clear()
            self._reasons.pop(run_id, None)

    def clear_interrupt(self, run_id: str) -> None:
        """Clear interrupt state before resuming via live plan steering."""
        self.begin_run(run_id)

    def is_interrupted(self, run_id: str) -> bool:
        """Return True if Esc, abort, or egress halt fired for run_id."""
        with self._lock:
            flag = self._interrupt_flags.get(run_id)
            return bool(flag is not None and flag.is_set())

    def interrupt_reason(self, run_id: str) -> InterruptReason | None:
        """Return recorded interrupt reason for run_id if any."""
        with self._lock:
            return self._reasons.get(run_id)

    def trigger_interrupt(
        self,
        run_id: str,
        reason: InterruptReason = InterruptReason.USER_ESC,
        detail: str = "Execution interrupted by operator.",
    ) -> SteeringOutcome:
        """Immediately flag run_id interrupted and notify bus subscribers."""
        self._mark_interrupted(run_id, reason)
        if self.bus is not None:
            self.bus.publish(
                ExecutionEvent(
                    topic=EventTopic.AGENT_STATE_CHANGED,
                    run_id=run_id,
                    source_agent="controller",
                    payload={
                        "state": AgentState.INTERRUPTED.value,
                        "reason": reason.value,
                        "detail": detail,
                    },
                )
            )
        return SteeringOutcome(
            run_id=run_id,
            action=SteeringAction.HALTED,
            reason=reason,
            detail=detail,
        )

    def apply_inline_edit(
        self,
        run_id: str,
        step: PlannedStep,
        edited_payload: str,
    ) -> tuple[PlannedStep, ExecutionEvent, str]:
        """Validate edited masked payload and emit a fresh APPROVAL_REQUESTED."""
        original = step.sanitized_payload or ""
        err = edit_error(original, edited_payload)
        if err:
            raise ValueError(err)

        updated_step = step.model_copy(update={"sanitized_payload": edited_payload})
        new_request_id = uuid4().hex
        event = build_approval_event(
            updated_step,
            run_id=run_id,
            request_id=new_request_id,
            enclave=self.enclave,
        )
        if self.bus is not None:
            self.bus.publish(event)
        return updated_step, event, new_request_id

    def handle_approval_decision(
        self,
        plan: CompiledPlan,
        step_index: int,
        decision: ApprovalDecision,
        current_elements: Sequence[UIElementNode] | None = None,
        steering_instruction: str = "",
        window_title: str = "",
    ) -> SteeringOutcome:
        """Process approval, inline edit, or abort/steering for plan.steps[step_index]."""
        if self.is_interrupted(plan.run_id):
            return SteeringOutcome(
                run_id=plan.run_id,
                action=SteeringAction.HALTED,
                reason=self.interrupt_reason(plan.run_id) or InterruptReason.USER_ESC,
                detail="Run already interrupted; refusing further execution.",
            )

        if not 0 <= step_index < len(plan.steps):
            return self.trigger_interrupt(
                plan.run_id,
                InterruptReason.ABORT_DECISION,
                detail="Invalid step index for approval decision.",
            )

        step = plan.steps[step_index]
        if decision.step_id != step.step_id:
            return self.trigger_interrupt(
                plan.run_id,
                InterruptReason.ABORT_DECISION,
                detail="Stale or mismatched step_id on ApprovalDecision.",
            )

        if decision.approved and not decision.requires_reapproval:
            rem_steps = list(plan.steps[step_index + 1 :])
            rem_notes = [annotate_step(s, enclave=self.enclave) for s in rem_steps]
            return SteeringOutcome(
                run_id=plan.run_id,
                action=SteeringAction.CONTINUE,
                active_step=step,
                remaining_steps=rem_steps,
                annotations=rem_notes,
                detail="Approval granted for current step.",
            )

        if decision.requires_reapproval and decision.edited_payload is not None:
            try:
                updated_step, _, req_id = self.apply_inline_edit(
                    plan.run_id, step, decision.edited_payload
                )
            except ValueError as exc:
                return self.trigger_interrupt(
                    plan.run_id,
                    InterruptReason.INLINE_EDIT,
                    detail=f"Rejected unsafe inline edit: {exc}",
                )

            updated_remaining = [updated_step, *plan.steps[step_index + 1 :]]
            notes = [annotate_step(s, enclave=self.enclave) for s in updated_remaining]
            return SteeringOutcome(
                run_id=plan.run_id,
                action=SteeringAction.REAPPROVAL_REQUESTED,
                reason=InterruptReason.INLINE_EDIT,
                active_step=updated_step,
                remaining_steps=updated_remaining,
                annotations=notes,
                next_request_id=req_id,
                detail="Payload edited; fresh approval required before execution.",
            )

        if steering_instruction.strip() and current_elements is not None:
            return self.replan_from_state(
                run_id=plan.run_id,
                instruction=steering_instruction,
                current_elements=current_elements,
                window_title=window_title or plan.window_title,
                completed_steps=plan.steps[:step_index],
                aborted_step=step,
            )

        return self.trigger_interrupt(
            plan.run_id,
            InterruptReason.ABORT_DECISION,
            detail=decision.reason or "Step aborted by operator.",
        )

    def replan_from_state(
        self,
        run_id: str,
        instruction: str,
        current_elements: Sequence[UIElementNode],
        window_title: str = "",
        completed_steps: Sequence[PlannedStep] = (),
        aborted_step: PlannedStep | None = None,
        masked_image_png: bytes | None = None,
    ) -> SteeringOutcome:
        """Re-compile remaining action plan cleanly from the live UI Graph state."""
        self.clear_interrupt(run_id)
        safe_instruction = self.enclave.sanitize_text(instruction.strip())
        completed_ids = [s.step_id for s in completed_steps]
        steer_prompt = (
            f"{safe_instruction} (continue from current UI after "
            f"{len(completed_ids)} completed step(s)"
        )
        if aborted_step is not None:
            steer_prompt += f"; replaced aborted step {aborted_step.step_id})"
        else:
            steer_prompt += ")"

        new_plan = self.planner.compile_plan(
            command=steer_prompt,
            elements=current_elements,
            window_title=window_title,
            run_id=run_id,
            masked_image_png=masked_image_png,
        )
        return SteeringOutcome(
            run_id=run_id,
            action=SteeringAction.REPLANNED,
            reason=InterruptReason.USER_ESC,
            active_step=new_plan.steps[0] if new_plan.steps else None,
            remaining_steps=new_plan.steps,
            annotations=new_plan.annotations,
            compiled_plan=new_plan,
            detail="Replanned cleanly from current UI state.",
        )
