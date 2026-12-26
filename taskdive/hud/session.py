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

FINISHED = {AgentState.FAILED, AgentState.INTERRUPTED, AgentState.COMPLETED}
TOPIC_STATES = {
    EventTopic.FRAME_MASKED: AgentState.GROUNDING,
    EventTopic.PLAN_COMPILED: AgentState.GROUNDING,
    EventTopic.TARGET_GROUNDED: AgentState.GROUNDING,
    EventTopic.APPROVAL_REQUESTED: AgentState.AWAITING_APPROVAL,
    EventTopic.ACTION_EXECUTED: AgentState.VERIFYING,
    EventTopic.BLOCKER_DETECTED: AgentState.RECOVERING,
    EventTopic.RECOVERY_APPLIED: AgentState.GROUNDING,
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
        self.state = AgentState.IDLE
        self.steps: list[str] = []
        self.current = -1
        self._incoming.connect(self._receive, Qt.QueuedConnection)
        self._unsubscribe = bus.subscribe("*", self._incoming.emit)

    @property
    def active(self):
        return self.state not in FINISHED and self.state != AgentState.IDLE

    def start(self, command: str):
        if self.active or not command.strip():
            return
        self.run_id = uuid4().hex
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
            self.state = AgentState.INTERRUPTED
            self.changed.emit()
            self._publish(EventTopic.AGENT_STATE_CHANGED, {"state": self.state.value})

    def close(self):
        self.interrupt()
        self._unsubscribe()

    @pyqtSlot(object)
    def _receive(self, event: ExecutionEvent):
        if event.run_id != self.run_id or not self.active:
            return
        data = event.payload
        if event.topic == EventTopic.AGENT_STATE_CHANGED:
            try:
                state = AgentState(data.get("state"))
            except ValueError:
                return
            if state == AgentState.IDLE:
                return
            self.state = state
        elif event.topic in TOPIC_STATES:
            self.state = TOPIC_STATES[event.topic]
        if event.topic == EventTopic.PLAN_COMPILED:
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
        self.changed.emit()
        self.runEvent.emit(event)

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
