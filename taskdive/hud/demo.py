"""An explicit, deterministic source of sample events, independent of the planner."""

from PyQt5.QtCore import QObject, QTimer

from taskdive import AgentState, EventTopic, ExecutionEvent

from .session import HudSession


class DemoRun(QObject):
    def __init__(self, session: HudSession, receipt=None):
        super().__init__(session)
        self.session = session
        self.receipt = receipt
        self.timer = QTimer(self)
        self.timer.setInterval(1250)
        self.timer.timeout.connect(self.advance)
        session.commandRequested.connect(self.begin)
        session.changed.connect(self.check_run)

    def check_run(self):
        if not self.session.active:
            self.timer.stop()
            if self.receipt:
                self.receipt.hide()

    def begin(self, run_id, command):
        self.run_id = run_id
        self.sequence = iter(
            [
                (EventTopic.PLAN_COMPILED, {"steps": ["locate", "inspect", "verify"]}),
                (
                    EventTopic.AGENT_STATE_CHANGED,
                    {"step_id": "inspect", "state": AgentState.EXECUTING},
                ),
                (EventTopic.ACTION_EXECUTED, {"step_id": "verify"}),
                (EventTopic.AGENT_STATE_CHANGED, {"state": AgentState.COMPLETED}),
            ]
        )
        self.timer.start()

    def advance(self):
        if not self.session.active or self.run_id != self.session.run_id:
            self.timer.stop()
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
        if topic == EventTopic.PLAN_COMPILED and self.receipt:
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
