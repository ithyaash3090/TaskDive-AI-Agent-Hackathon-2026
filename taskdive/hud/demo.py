"""An explicit, deterministic source of sample events, independent of the planner."""

from PyQt5.QtCore import QObject, QTimer

from taskdive import (
    AgentState,
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    GroundSource,
    PlannedStep,
    RiskTier,
    UIElementNode,
)
from taskdive.schemas import BlockerClass

from .session import HudSession


def recovery_example():
    """Emit the same two attempts on every run of the fictional ledger."""
    blocker = {
        "step_id": "inspect",
        "blocker": BlockerClass.FOCUS_LOSS,
        "max_attempts": 2,
    }
    for attempt in (1, 2):
        step = {"step_id": "inspect", "attempt": attempt}
        yield EventTopic.BLOCKER_DETECTED, blocker | step | {"cached": attempt == 1}
        yield EventTopic.RECOVERY_APPLIED, step
        yield EventTopic.STATE_VERIFIED, step | {"passed": attempt == 2}


class DemoRun(QObject):
    def __init__(self, session: HudSession, receipt=None):
        super().__init__(session)
        self.session = session
        self.receipt = receipt
        self.request_id = None
        self.timer = QTimer(self)
        self.timer.setInterval(1250)
        self.timer.timeout.connect(self.advance)
        session.commandRequested.connect(self.begin)
        session.changed.connect(self.check_run)
        session.runEvent.connect(self.on_decision)

    def check_run(self):
        if not self.session.active:
            self.timer.stop()
            if self.receipt:
                self.receipt.hide()

    def begin(self, run_id, command):
        self.run_id = run_id
        self.request_id = None
        mode = command.casefold().split()[0]
        self.needs_review = mode == "send"
        self.recovery_demo = mode == "recover"
        self.plan = ["locate", "inspect", "verify"]
        if self.needs_review:
            self.plan.insert(2, "send")
        self.sequence = iter(
            [
                (EventTopic.PLAN_COMPILED, {"steps": self.plan}),
                (
                    EventTopic.AGENT_STATE_CHANGED,
                    {"step_id": "inspect", "state": AgentState.EXECUTING},
                ),
                *(recovery_example() if self.recovery_demo else ()),
                (EventTopic.ACTION_EXECUTED, {"step_id": "verify"}),
                (EventTopic.AGENT_STATE_CHANGED, {"state": AgentState.COMPLETED}),
            ]
        )
        self.timer.start()

    def ask(self, payload):
        self.timer.stop()
        if self.receipt:
            target = self.receipt.target(sending=True)
            if target is None:
                self.session.interrupt()
                return
        else:
            target = UIElementNode(
                element_id="demo-send",
                name="Mail / Send",
                source=GroundSource.UIA_FAST_PATH,
                bounds=BoundingBox(x=16, y=16, width=96, height=40),
            )
        step = PlannedStep(
            step_id="send",
            action_type="send_email",
            intent="Send a payment reminder",
            sanitized_payload=payload,
            risk_tier=RiskTier.EXTERNAL_COMMIT,
            target=target,
        )
        request = ExecutionEvent(
            run_id=self.run_id,
            source_agent="demo",
            topic=EventTopic.APPROVAL_REQUESTED,
            payload={"step": step},
        )
        self.request_id = request.event_id
        self.session.bus.publish(request)

    def on_decision(self, event):
        if (
            event.topic != EventTopic.APPROVAL_DECIDED
            or event.source_agent != "hud"
            or not self.request_id
            or event.payload.get("request_id") != self.request_id
        ):
            return
        self.request_id = None
        if event.payload.get("requires_reapproval"):
            self.ask(event.payload["edited_payload"])
        elif event.payload.get("approved"):
            if self.receipt:
                self.receipt.hide()
            self.timer.start()

    def advance(self):
        if not self.session.active or self.run_id != self.session.run_id:
            self.timer.stop()
            return
        if self.request_id:
            return
        if self.needs_review and self.session.state == AgentState.EXECUTING:
            self.needs_review = False
            self.ask(
                "To [EMAIL_1]\nPlease confirm payment of $1,240.00 for [INVOICE_ID_1]."
            )
            return
        item = next(self.sequence, None)
        if item is None:
            self.timer.stop()
            return
        topic, payload = item
        self.session.bus.publish(
            ExecutionEvent(
                run_id=self.run_id, source_agent="demo", topic=topic, payload=payload
            )
        )
        if (
            topic == EventTopic.PLAN_COMPILED
            and self.receipt
            and not self.recovery_demo
        ):
            target = self.receipt.target()
            if target:
                self.session.bus.publish(
                    ExecutionEvent(
                        run_id=self.run_id,
                        source_agent="demo",
                        topic=EventTopic.TARGET_GROUNDED,
                        payload={"step_id": "locate", "target": target},
                    )
                )
