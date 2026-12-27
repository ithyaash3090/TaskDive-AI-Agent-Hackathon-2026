from threading import Thread

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest

from taskdive import (
    AgentState,
    EventTopic,
    ExecutionEvent,
    InMemoryEventBus,
    PlannedStep,
)
from taskdive.hud.demo import DemoRun
from taskdive.hud.session import HudSession
from taskdive.hud.spotlight import STATES, Spotlight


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


def test_motion_follows_task_and_settles_when_hidden(hud, qt, monkeypatch):
    monkeypatch.setattr("taskdive.hud.motion.animations_enabled", lambda: True)
    hud.hide()
    hud.present()
    motion = hud.motion
    assert motion.state() == motion.Running and motion.loopCount() == 1
    geometry = hud.geometry()
    motion.setCurrentTime(motion.duration() // 2)
    assert hud.mark.progress == hud.command.progress == .5
    assert hud.geometry() == geometry
    motion.setCurrentTime(motion.duration())
    assert motion.state() == motion.Stopped
    enter(hud)
    assert hud.mark.tone == "work" and motion.loopCount() == -1
    hud.hide()
    assert motion.state() == motion.Stopped and hud.mark.progress == 1
    hud.present()
    assert motion.state() == motion.Running
    emit(hud, EventTopic.AGENT_STATE_CHANGED, state="COMPLETED")
    qt.processEvents()
    assert hud.mark.tone == "done" and motion.loopCount() == 1
    monkeypatch.setattr("taskdive.hud.motion.animations_enabled", lambda: False)
    hud.sync_appearance()
    assert motion.state() == motion.Stopped
    assert hud.mark.progress == hud.command.progress == 1
    enter(hud)
    assert motion.state() == motion.Stopped


def test_arrow_history_preserves_draft_and_never_submits(hud, qt):
    requested = []
    hud.session.commandRequested.connect(lambda *args: requested.append(args))
    for text in ("one", "send hi to Blue Team Lab on WhatsApp", "three", "three"):
        enter(hud, text)
        emit(hud, EventTopic.AGENT_STATE_CHANGED, state="COMPLETED")
        qt.processEvents()
    hud.hide()
    hud.present()
    hud.command.setText("unsent draft")
    for key, expected in [
        (Qt.Key_Up, "three"),
        (Qt.Key_Up, "send hi to Blue Team Lab on WhatsApp"),
        (Qt.Key_Up, "one"),
        (Qt.Key_Up, "one"),
        (Qt.Key_Down, "send hi to Blue Team Lab on WhatsApp"),
        (Qt.Key_Down, "three"),
        (Qt.Key_Down, "unsent draft"),
        (Qt.Key_Down, "unsent draft"),
    ]:
        QTest.keyClick(hud.command, key)
        assert hud.command.text() == expected
        assert hud.command.cursorPosition() == len(expected)
    assert len(requested) == 4
    assert "Blue Team Lab" not in repr(hud.session.bus.history())


def test_history_edits_escape_and_limit(hud, qt):
    for i in range(52):
        enter(hud, f"command {i}")
        hud.session.interrupt()
        qt.processEvents()
    for _ in range(54):
        QTest.keyClick(hud.command, Qt.Key_Up)
    assert hud.command.text() == "command 2"
    QTest.keyClicks(hud.command, " edited")
    QTest.keyClick(hud.command, Qt.Key_Up)
    assert hud.command.text() == "command 51"
    QTest.keyClick(hud.command, Qt.Key_Down)
    assert hud.command.text() == "command 2 edited"
    QTest.keyClick(hud.command, Qt.Key_Escape)
    QTest.keyClick(hud.command, Qt.Key_Up)
    assert hud.command.text() == "command 51"
    QTest.keyClick(hud.command, Qt.Key_Down)
    assert not hud.command.text()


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


def test_recovery_requires_verification_of_the_current_attempt(hud, qt):
    hud.setFixedWidth(400)
    enter(hud)
    emit(hud, EventTopic.PLAN_COMPILED, steps=["ledger", "next"])
    emit(
        hud,
        EventTopic.BLOCKER_DETECTED,
        step_id="ledger",
        blocker="FOCUS_LOSS",
        attempt=1,
        max_attempts=2,
        cached=True,
    )
    emit(hud, EventTopic.STATE_VERIFIED, step_id="ledger", attempt=1, passed=True)
    qt.processEvents()
    assert hud.status.text() == "Recovering"
    assert "Window lost focus" in hud.recovery_notice.text()
    assert "Attempt 1 of 2" in hud.recovery_notice.text()
    assert hud.recovery_notice.property("phase") == "healing"
    assert hud.recovery_notice.wordWrap()
    assert hud.card.rect().contains(hud.recovery_notice.geometry())
    emit(hud, EventTopic.RECOVERY_APPLIED, step_id="ledger", attempt=1)
    emit(hud, EventTopic.STATE_VERIFIED, step_id="next", attempt=1, passed=True)
    emit(hud, EventTopic.STATE_VERIFIED, step_id="ledger", attempt=2, passed=True)
    qt.processEvents()
    assert hud.status.text() == "Verifying recovery"
    assert hud.recovery_notice.property("phase") == "checking"
    emit(hud, EventTopic.STATE_VERIFIED, step_id="ledger", attempt=1, passed=False)
    qt.processEvents()
    assert hud.status.text() == "Recovery not verified"
    assert hud.recovery_notice.property("phase") == "retry"
    hud.session.interrupt()
    emit(hud, EventTopic.STATE_VERIFIED, step_id="ledger", attempt=1, passed=True)
    qt.processEvents()
    assert hud.status.text() == "Interrupted"
    assert not hud.recovery_notice.isVisible()


def test_native_recovery_demo_repeats_the_same_feedback(hud, qt):
    demo = DemoRun(hud.session)
    expected = [
        "Grounding",
        "Executing",
        "Recovering",
        "Verifying recovery",
        "Recovery not verified",
        "Recovering",
        "Verifying recovery",
        "Recovered",
        "Verifying",
        "Completed",
    ]
    for _ in range(2):
        enter(hud, "Recover ledger")
        assert not hud.recovery_notice.isVisible()
        for label in expected:
            demo.advance()
            qt.processEvents()
            assert hud.status.text() == label
    assert not hud.session.bus.history(EventTopic.APPROVAL_DECIDED)


def test_no_shortcut_still_usable(hud, qt):
    if qt.platformName() != "windows":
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


def test_live_spotlight_stays_capturable_without_display_affinity(qt, monkeypatch):
    monkeypatch.setattr("taskdive.hud.spotlight.transparency_enabled", lambda: False)
    if hasattr(ctypes_mod := __import__("ctypes"), "windll"):
        calls = []
        monkeypatch.setattr(
            ctypes_mod.windll.user32,
            "SetWindowDisplayAffinity",
            lambda *args: calls.append(args) or 1,
            raising=False,
        )
    else:
        calls = []

    live_hud = Spotlight(HudSession(InMemoryEventBus()), demo=False, live=True)
    try:
        assert bool(live_hud.windowFlags() & Qt.NoDropShadowWindowHint)
        assert not live_hud.testAttribute(Qt.WA_TranslucentBackground)
        assert live_hud.graphicsEffect() is None
        assert calls == []
    finally:
        live_hud.close()
        live_hud.deleteLater()
        qt.processEvents()


def test_translucent_spotlight_follows_app_theme(qt, monkeypatch):
    from taskdive.hud.styles.appearance import DARK, LIGHT

    monkeypatch.setattr("taskdive.hud.spotlight.transparency_enabled", lambda: True)
    colors = DARK
    monkeypatch.setattr("taskdive.hud.spotlight.system_colors", lambda: colors)
    window = Spotlight(HudSession(InMemoryEventBus()), live=True)
    try:
        window.show()
        qt.processEvents()
        assert window.testAttribute(Qt.WA_TranslucentBackground)
        assert window.mask().isEmpty()
        assert "rgba(35, 38, 48, 227)" in window.styleSheet()
        window.command.setText("Open Calculator")
        colors = LIGHT
        window.sync_appearance()
        assert "rgba(255, 255, 255, 234)" in window.styleSheet()
        assert window.command.text() == "Open Calculator"
    finally:
        window.close()
        window.deleteLater()
        qt.processEvents()


def test_taskdive_icon_survives_hotkey_reopen(hud):
    icon = hud.windowIcon()
    assert {16, 32, 48, 256} <= {size.width() for size in icon.availableSizes()}
    image = icon.pixmap(32, 32).toImage()
    assert image.pixelColor(0, 0).alpha() == 0
    assert image.pixelColor(16, 8).red() > 200
    hud.hide()
    hud.present()
    assert hud.windowIcon().cacheKey() == icon.cacheKey()
