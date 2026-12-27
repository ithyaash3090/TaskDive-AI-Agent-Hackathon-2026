"""The Qt boundary for one locally initiated run at a time."""

from uuid import uuid4

from PyQt5.QtCore import QObject, Qt, pyqtSignal, pyqtSlot

from taskdive import (
    AgentState,
    EventTopic,
    ExecutionEvent,
    InMemoryEventBus,
    PlannedStep,
)
from taskdive.schemas import ApprovalDecision

from .approval import Review, edit_error
from .recovery import RecoveryFeedback

FINISHED = {AgentState.FAILED, AgentState.INTERRUPTED, AgentState.COMPLETED}
TOPIC_STATES = {
    EventTopic.FRAME_MASKED: AgentState.GROUNDING,
    EventTopic.PLAN_COMPILED: AgentState.GROUNDING,
    EventTopic.TARGET_GROUNDED: AgentState.GROUNDING,
    EventTopic.APPROVAL_REQUESTED: AgentState.AWAITING_APPROVAL,
    EventTopic.ACTION_EXECUTED: AgentState.VERIFYING,
    EventTopic.EGRESS_ALERT: AgentState.FAILED,
}


class HudSession(QObject):
    """Receive worker events on the GUI thread. Never retain commands in bus history."""

    commandRequested = pyqtSignal(str, str)
    changed = pyqtSignal()
    runEvent = pyqtSignal(object)
    _incoming = pyqtSignal(object)

    def __init__(self, bus: InMemoryEventBus):
        super().__init__()
        self.bus = bus
        self.run_id = ""
        self.draft_event = None
        self.detail = ""
        self.state = AgentState.IDLE
        self.steps: list[str] = []
        self.current = -1
        self.pending: Review | None = None
        self.awaiting_revision = False
        self.recovery: RecoveryFeedback | None = None
        self._reviewed: set[str] = set()
        self._incoming.connect(self._receive, Qt.QueuedConnection)
        self._unsubscribe = bus.subscribe("*", self._incoming.emit)

    @property
    def active(self):
        return self.state not in FINISHED and self.state != AgentState.IDLE

    def start(self, command: str, *, run_id=None, draft_event=None):
        if self.active or not command.strip():
            return
        self.run_id = run_id or uuid4().hex
        self.draft_event = draft_event
        self.detail = ""
        self._reviewed.clear()
        self.awaiting_revision = False
        self.recovery = None
        self.state = AgentState.CAPTURING
        self.steps = []
        self.current = -1
        self.changed.emit()
        self._publish(EventTopic.COMMAND_SUBMITTED, {})
        if self.active:
            # Only the local command consumer should see free-form input.
            self.commandRequested.emit(self.run_id, command.strip())

    def _publish(self, topic, payload):
        event = ExecutionEvent(
            topic=topic, run_id=self.run_id, source_agent="hud", payload=payload
        )
        try:
            self.bus.publish(event)
        except Exception:
            # An exception escaping a Qt slot can terminate the GUI. Never log a payload.
            self.state = AgentState.FAILED
            self.changed.emit()

    def interrupt(self):
        if self.active:
            if self.pending:
                self.resolve(self.pending.request_id, abort=True)
                return
            self.state = AgentState.INTERRUPTED
            self.detail = "Stopped"
            self.awaiting_revision = False
            self.recovery = None
            self.changed.emit()
            self._publish(EventTopic.AGENT_STATE_CHANGED, {"state": self.state.value})

    def close(self):
        self.interrupt()
        self._unsubscribe()

    def resolve(self, request_id: str, *, abort=False, edited=None):
        review = self.pending
        if not review or review.request_id != request_id or not self.active:
            return
        if edited is not None and (
            abort
            or not review.payload
            or edited == review.payload
            or edit_error(review.payload, edited)
        ):
            return
        self.pending = None
        self.awaiting_revision = edited is not None
        if abort:
            self.state = AgentState.INTERRUPTED
        elif not self.awaiting_revision:
            self.state = AgentState.EXECUTING
        decision = ApprovalDecision(
            step_id=review.step.step_id,
            approved=not abort and not self.awaiting_revision,
            edited_payload=edited,
            requires_reapproval=self.awaiting_revision,
            reason="operator_abort" if abort else None,
        )
        self.changed.emit()
        self._publish(
            EventTopic.APPROVAL_DECIDED,
            {
                "request_id": request_id,
                "target_id": review.step.target.element_id,
                **decision.model_dump(),
            },
        )
        if abort:
            self._publish(EventTopic.AGENT_STATE_CHANGED, {"state": self.state.value})

    def _request_review(self, event):
        try:
            review = Review.read(event)
            if review.request_id in self._reviewed:
                if (
                    self.pending
                    and review.request_id == self.pending.request_id
                    and review != self.pending
                ):
                    raise ValueError("Request changed under the same ID")
                return
            if self.steps and review.step.step_id not in self.steps:
                raise ValueError("Step is outside this plan")
        except (ValueError, TypeError):
            self.pending = None
            self.awaiting_revision = False
            self.state = AgentState.FAILED
            self.changed.emit()
            return
        self._reviewed.add(review.request_id)
        self.recovery = None
        self.pending = review
        self.awaiting_revision = False
        self.state = AgentState.AWAITING_APPROVAL
        if self.steps:
            self.current = self.steps.index(review.step.step_id)
        self.changed.emit()
        self.runEvent.emit(event)

    @pyqtSlot(object)
    def _receive(self, event: ExecutionEvent):
        if event.run_id != self.run_id or not self.active:
            return
        data = event.payload
        if event.topic == EventTopic.APPROVAL_REQUESTED:
            self._request_review(event)
            return
        if self.pending or self.awaiting_revision:
            if event.topic in {
                EventTopic.PLAN_COMPILED,
                EventTopic.EGRESS_ALERT,
                EventTopic.TARGET_GROUNDED,
            }:
                self.pending = None
                self.awaiting_revision = False
                self.state = AgentState.FAILED
                self.changed.emit()
            elif event.topic == EventTopic.AGENT_STATE_CHANGED and data.get(
                "state"
            ) in (AgentState.INTERRUPTED, AgentState.FAILED):
                self.pending = None
                self.awaiting_revision = False
                self.state = AgentState(data["state"])
                self.changed.emit()
            elif event.topic == EventTopic.APPROVAL_DECIDED:
                self.runEvent.emit(event)
            return
        if event.topic in {
            EventTopic.BLOCKER_DETECTED,
            EventTopic.RECOVERY_APPLIED,
            EventTopic.STATE_VERIFIED,
        }:
            if self._update_recovery(event.topic, data):
                self.changed.emit()
                self.runEvent.emit(event)
            return
        if event.topic == EventTopic.AGENT_STATE_CHANGED:
            try:
                state = AgentState(data.get("state"))
            except ValueError:
                return
            if state == AgentState.IDLE:
                return
            self.state = state
            if event.source_agent == "desktop" or (
                event.source_agent == "runtime" and "detail" in data
            ):
                self.detail = data.get("detail", "")
        elif event.topic in TOPIC_STATES:
            self.state = TOPIC_STATES[event.topic]
        if event.topic == EventTopic.PLAN_COMPILED:
            self.recovery = None
            steps = data.get("steps")
            if isinstance(steps, (tuple, list)):
                self.steps = []
                for step in steps:
                    if isinstance(step, PlannedStep):
                        step = step.step_id
                    elif isinstance(step, dict):
                        step = step.get("step_id")
                    if isinstance(step, str) and step:
                        self.steps.append(step)
                self.current = 0 if self.steps else -1
        if data.get("step_id") in self.steps:
            self.current = self.steps.index(data["step_id"])
            if self.recovery and self.recovery.step_id != data["step_id"]:
                self.recovery = None
        self.changed.emit()
        self.runEvent.emit(event)

    def _update_recovery(self, topic, payload):
        current_step = (
            self.steps[self.current] if 0 <= self.current < len(self.steps) else None
        )
        step_id = payload.get("step_id", current_step)
        if step_id is not None and (not isinstance(step_id, str) or not step_id):
            return False
        if self.steps and step_id not in self.steps:
            return False
        if topic == EventTopic.BLOCKER_DETECTED:
            recovery = RecoveryFeedback.detected(step_id, payload)
            previous = self.recovery
            if (
                previous
                and previous.step_id == step_id
                and previous.attempt
                and (not recovery.attempt or recovery.attempt <= previous.attempt)
            ):
                return False
            self.recovery = recovery
            self.state = AgentState.RECOVERING
            if step_id in self.steps:
                self.current = self.steps.index(step_id)
            return True
        if self.recovery:
            update = self.recovery.advance(topic, step_id, payload)
            if update is self.recovery:
                return False
            self.recovery = update
            self.state = {
                "checking": AgentState.VERIFYING,
                "restored": AgentState.GROUNDING,
                "retry": AgentState.RECOVERING,
            }[update.phase]
            return True
        if topic == EventTopic.RECOVERY_APPLIED:
            # Keep the older status behavior for producers that omit blocker events.
            self.state = AgentState.GROUNDING
            return True
        return False

    def breadcrumbs(self):
        # Avoid displaying planner intent, which may contain sensitive values.
        if not self.steps:
            return "Waiting for plan" if self.active else ""
        start = max(0, min(self.current - 1, len(self.steps) - 3))
        parts = []
        for i in range(start, min(len(self.steps), start + 3)):
            text = f"Step {i + 1}"
            if i == self.current:
                text = f"● {text} of {len(self.steps)}"
            parts.append(text)
        return "    ›    ".join(parts)
