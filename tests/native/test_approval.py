import pytest
from PyQt5.QtCore import Qt, QEvent
from PyQt5.QtGui import QKeyEvent
from PyQt5.QtTest import QTest

from taskdive import AgentState, EventTopic, ExecutionEvent, RiskTier
from taskdive.hud import spotlight
from taskdive.hud.demo import DemoRun
from taskdive.hud.styles.appearance import DARK, LIGHT
from taskdive.schemas import ApprovalDecision


def step():
    return {
        "step_id": "send-1",
        "intent": "internal context only",
        "action_type": "send_email",
        "risk_tier": "EXTERNAL_COMMIT",
        "sanitized_payload": "Send [INVOICE_ID_1] to [EMAIL_1]",
        "target": {
            "element_id": "send",
            "name": "Mail / Send",
            "source": "UIA_FAST_PATH",
            "confidence": 0.98,
            "bounds": {"x": 20, "y": 240, "width": 80, "height": 40},
        },
    }


def publish(hud, qt, topic=EventTopic.APPROVAL_REQUESTED, **payload):
    event = ExecutionEvent(
        run_id=hud.session.run_id, topic=topic, source_agent="test", payload=payload
    )
    hud.session.bus.publish(event)
    qt.processEvents()
    return event


def decisions(hud):
    return [e.payload for e in hud.session.bus.history(EventTopic.APPROVAL_DECIDED)]


def test_appearance_change_keeps_unsubmitted_review(hud, qt, monkeypatch):
    hud.session.start("Send")
    publish(hud, qt, step=step())
    pending = hud.session.pending
    hud.pill.toggle_edit()
    text = "Please send [INVOICE_ID_1] to [EMAIL_1]"
    hud.pill.body.setPlainText(text)
    colors = DARK if hud.colors is LIGHT else LIGHT
    monkeypatch.setattr(spotlight, "system_colors", lambda: colors)
    hud.sync_appearance()
    qt.processEvents()
    assert colors["commit"] in hud.pill.styleSheet()
    assert hud.session.pending is pending and not decisions(hud)
    assert hud.pill.editing and hud.pill.body.toPlainText() == text
    assert hud.pill.accept.isEnabled()


def test_idle_timer_pauses_for_run_and_review(hud, qt):
    hud.session.start("Send")
    assert not hud.idle_timer.isActive()
    hud.hide()
    publish(hud, qt, step=step())
    assert hud.isVisible() and not hud.idle_timer.isActive()
    hud.idle_timer.timeout.emit()
    assert hud.isVisible() and hud.session.pending and not decisions(hud)
    hud.session.interrupt()
    assert hud.idle_timer.isActive() and hud.idle_timer.interval() == 30_000


def test_only_a_fresh_enter_approves_once(hud, qt):
    hud.session.start("Send")
    request = publish(hud, qt, step=step())
    assert hud.pill.isVisible() and hud.pill.body.isReadOnly()
    assert "Mail / Send" in hud.pill.title.text()
    assert "internal context" not in hud.pill.title.text()
    assert hud.session.state == AgentState.AWAITING_APPROVAL
    publish(hud, qt, EventTopic.AGENT_STATE_CHANGED, state="EXECUTING")
    assert hud.session.state == AgentState.AWAITING_APPROVAL
    qt.sendEvent(
        hud.pill, QKeyEvent(QEvent.KeyPress, Qt.Key_Return, Qt.NoModifier, "", True)
    )
    assert not decisions(hud)
    QTest.keyClick(hud.pill, Qt.Key_Return)
    hud.session.resolve(request.event_id)
    hud.session.bus.publish(request)
    qt.processEvents()
    assert not hud.pill.isVisible()
    (result,) = decisions(hud)
    assert ApprovalDecision.model_validate(result).approved
    assert result["request_id"] == request.event_id
    assert result["target_id"] == "send"
    assert result["step_id"] == "send-1"


@pytest.mark.parametrize("method", ["escape", "close", "abort", "editing"])
def test_abort_never_grants_approval(hud, qt, method):
    hud.session.start("Send")
    publish(hud, qt, step=step())
    if method == "close":
        hud.close()
    elif method == "abort":
        hud.pill.abort.click()
    elif method == "editing":
        QTest.keyClick(hud.pill, Qt.Key_E)
        QTest.keyClick(hud.pill.body, Qt.Key_Escape)
    else:
        QTest.keyClick(hud.pill, Qt.Key_Escape)
    assert hud.session.state == AgentState.INTERRUPTED
    assert len(decisions(hud)) == 1
    assert decisions(hud)[0]["approved"] is False


@pytest.mark.parametrize(
    "invalid",
    [
        {"risk_tier": RiskTier.SAFE_READ},
        {"target": None},
        {"step_id": ""},
        {"sanitized_payload": "This is private@example.test"},
        {"sanitized_payload": "Bad [TOKEN"},
    ],
)
def test_incomplete_or_sensitive_request_fails_closed(hud, qt, invalid):
    hud.session.start("Example")
    publish(hud, qt, step=step() | invalid)
    assert hud.session.state == AgentState.FAILED
    assert not hud.pill.isVisible()
    assert not decisions(hud)


def test_changed_request_cannot_use_previous_decision(hud, qt):
    hud.session.start("Send")
    publish(hud, qt, request_id="old", step=step())
    revised = step() | {"sanitized_payload": "Changed [EMAIL_1]"}
    publish(hud, qt, request_id="new", step=revised)
    hud.session.resolve("old")
    assert not decisions(hud)
    assert "Changed" in hud.pill.body.toPlainText()
    publish(hud, qt, request_id="new", step=step())
    assert hud.session.state == AgentState.FAILED
    assert not decisions(hud)


def test_inline_edit_requires_new_request(hud, qt):
    hud.session.start("Send")
    original = publish(hud, qt, step=step())
    QTest.keyClick(hud.pill, Qt.Key_E)
    assert hud.pill.editing
    QTest.keyClick(hud.pill.body, Qt.Key_Return)
    assert not decisions(hud)
    hud.pill.body.setPlainText("Changed [INVOICE_ID_1] for [EMAIL_1]")
    hud.pill.accept.click()
    (edit,) = decisions(hud)
    assert not edit["approved"] and edit["requires_reapproval"]
    assert hud.session.awaiting_revision
    hud.session.bus.publish(original)
    qt.processEvents()
    assert not hud.pill.isVisible()
    publish(hud, qt, step=step() | {"sanitized_payload": edit["edited_payload"]})
    hud.pill.accept.click()
    assert [result["approved"] for result in decisions(hud)] == [False, True]


def test_demo_stops_before_commit(hud, qt):
    demo = DemoRun(hud.session)
    hud.session.start("Send reminder")
    for _ in range(5):
        demo.advance()
        qt.processEvents()
    assert not demo.timer.isActive()
    assert hud.pill.isVisible()
    assert not hud.session.bus.history(EventTopic.ACTION_EXECUTED)
    hud.pill.accept.click()
    qt.processEvents()
    assert demo.timer.isActive()
    for _ in range(2):
        demo.advance()
        qt.processEvents()
    assert hud.session.state == AgentState.COMPLETED
