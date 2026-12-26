from threading import Thread

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest

from taskdive import AgentState, EventTopic, ExecutionEvent, PlannedStep
from taskdive.hud.demo import DemoRun
from taskdive.hud.spotlight import STATES


def enter(hud, text="Inspect [INVOICE_ID_1]"):
    hud.command.setText(text)
    QTest.keyClick(hud.command, Qt.Key_Return)


def emit(hud, topic, **payload):
    hud.session.bus.publish(
        ExecutionEvent(
            run_id=hud.session.run_id,
            topic=topic,
            source_agent="worker",
            payload=payload,
        )
    )


def test_command_is_transient_and_scoped(hud, qt):
    requested = []
    hud.session.commandRequested.connect(lambda *args: requested.append(args))
    enter(hud, "  ")
    assert not hud.session.active
    enter(hud, "  inspect confidential  ")
    assert requested == [(hud.session.run_id, "inspect confidential")]
    assert hud.session.active and not hud.command.isEnabled()
    assert not hud.command.text()
    assert "confidential" not in str(hud.session.bus.history())
    hud.session.start("duplicate")
    assert len(requested) == 1
    QTest.keyClick(hud.action, Qt.Key_Escape)
    assert hud.session.state == AgentState.INTERRUPTED
    assert hud.session.bus.history()[-1].payload == {"state": "INTERRUPTED"}
    emit(hud, EventTopic.AGENT_STATE_CHANGED, state="COMPLETED")
    qt.processEvents()
    assert hud.status.text() == "Interrupted"


def test_breadcrumbs_from_worker_and_stale_event_rejection(hud, qt):
    enter(hud)
    steps = [
        PlannedStep(intent="private", step_id=str(i), action_type="read")
        for i in range(5)
    ]

    def worker():
        emit(hud, EventTopic.PLAN_COMPILED, steps=steps)
        emit(hud, EventTopic.AGENT_STATE_CHANGED, state="EXECUTING", step_id="3")

    thread = Thread(target=worker)
    thread.start()
    thread.join()
    assert hud.session.state == AgentState.CAPTURING
    qt.processEvents()
    assert "Step 4 of 5" in hud.trail.text()
    assert "private" not in hud.trail.text()
    assert hud.status.text() == "Executing"
    emit(hud, EventTopic.AGENT_STATE_CHANGED, state="FAILED")
    hud.action.click()
    enter(hud, "New")
    qt.processEvents()
    assert hud.status.text() == "Capturing"
    assert "Step 4" not in hud.trail.text()


@pytest.mark.parametrize("state", list(AgentState))
def test_status_mapping(hud, qt, state):
    if state != AgentState.IDLE:
        enter(hud)
        emit(hud, EventTopic.AGENT_STATE_CHANGED, state=state.value)
    qt.processEvents()
    assert hud.status.text() == STATES[state][0]


def test_demo_and_eject(hud, qt):
    demo = DemoRun(hud.session)
    enter(hud)
    for label in ["Grounding", "Executing", "Verifying", "Completed"]:
        demo.advance()
        qt.processEvents()
        assert hud.status.text() == label
    assert not demo.timer.isActive()
    assert hud.command.isEnabled()
    enter(hud)
    hud.close()
    assert not demo.timer.isActive()
    assert hud.session.state == AgentState.INTERRUPTED


def test_no_shortcut_still_usable(hud, qt):
    if qt.platformName() == "offscreen":
        hud.enable_hotkey()
        assert "unavailable" in hud.hint.text()
    hud.command.setText("text")
    QTest.keyClick(hud.command, Qt.Key_Escape)
    assert not hud.command.text()
    assert hud.isVisible()


def test_subscriber_failure_does_not_escape_qt(hud):
    def broken(event):
        raise RuntimeError("private error")

    hud.session.bus.subscribe(EventTopic.COMMAND_SUBMITTED, broken)
    enter(hud)
    assert hud.status.text() == "Failed"
    assert hud.command.isEnabled()
