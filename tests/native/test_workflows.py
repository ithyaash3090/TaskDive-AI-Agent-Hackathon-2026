"""Exercise the actual IPC boundary without sending input to the desktop."""

from concurrent.futures import ThreadPoolExecutor
from time import monotonic

import pytest
from PyQt5.QtTest import QTest

from taskdive import AgentState, EventTopic, ExecutionEvent
from taskdive.hud.workflows import WorkflowLink, request_spotlight
from taskdive.memory.store import AuditRunRecord


def test_open_workflows_from_bar_and_tray(hud, monkeypatch):
    from PyQt5.QtWidgets import QSystemTrayIcon

    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    opened = []
    hud.enable_workflows(lambda: opened.append(True))
    hud.enable_tray()
    hud.workflows.click()
    hud.site_action.trigger()
    assert len(opened) == 2
    hud.session.start("Inspect")
    assert not hud.site_action.isEnabled()
    assert hud.workflows.isHidden()
    hud.session.interrupt()
    assert hud.site_action.isEnabled()
    hud.tray = None


@pytest.fixture
def link(hud, tmp_path):
    server = WorkflowLink(hud, tmp_path)
    assert server.server.isListening(), server.server.errorString()
    with ThreadPoolExecutor(1) as worker:

        def send(command=None):
            future = worker.submit(request_spotlight, tmp_path, command)
            deadline = monotonic() + 3
            while not future.done():
                assert monotonic() < deadline
                QTest.qWait(5)
            return future.result()

        yield send, server.store
    server.close()
    assert not request_spotlight(tmp_path)["connected"]


def test_draft_is_explicit_and_never_clobbers_input(hud, link):
    send, store = link
    requested = []
    hud.session.commandRequested.connect(lambda *args: requested.append(args))
    hud.hide()
    assert send()["connected"] and not hud.isVisible()
    assert send("")["connected"] and hud.isVisible()
    command = 'Open Notepad and type "private note"'
    assert send(command)["connected"]
    assert hud.command.text() == command
    assert send("another command")["error"]
    assert "private" not in str(send())
    assert not store.list_runs() and not requested
    hud.submit()
    assert requested == [(hud.session.run_id, command)]
    assert send("more")["error"]
    assert not hud.command.text()
    assert send()["active"]["run_id"] == hud.session.run_id
    assert send()["active"]["status"] == "CAPTURING"
    hud.session.interrupt()
    assert send()["active"] is None
    (only,) = store.list_runs()
    assert only.command == "Write in Notepad"
    assert only.status == "INTERRUPTED"
    assert "private" not in str(only)


def test_native_tasks_and_existing_vision_record(hud, link, qt):
    send, store = link
    assert send("a" * 513)["error"]
    for vision in [False, True]:
        hud.session.start("Calculate 24 * 34")
        run_id = hud.session.run_id
        if vision:
            store.record_run(
                AuditRunRecord(
                    run_id=run_id,
                    command="Recorded vision task",
                    status="COMPLETED",
                    metadata={"elapsed_ms": 9},
                )
            )
        hud.session.bus.publish(
            ExecutionEvent(
                run_id=run_id,
                topic=EventTopic.AGENT_STATE_CHANGED,
                source_agent="desktop",
                payload={"state": AgentState.COMPLETED.value},
            )
        )
        qt.processEvents()
        assert send()["active"] is None
        run, _ = store.get_run_detail(run_id)
        assert run.status == "COMPLETED"
        if vision:
            assert run.command == "Recorded vision task"
            assert run.metadata == {"elapsed_ms": 9}
        else:
            assert run.command == "Calculator task"
    assert len(store.list_runs()) == 2


def test_due_draft_waits_for_idle_desktop(hud, tmp_path):
    from datetime import datetime
    from taskdive.schedules import Schedule

    server = WorkflowLink(hud, tmp_path)
    try:
        start = datetime(2020, 1, 1)
        spec = Schedule(command="Open Calculator", repeat="daily", start=start)
        server.store.add_schedule(spec, start)
        hud.hide()
        hud.command.setText("Busy")
        server._scheduled()
        assert hud.command.text() == "Busy"
        hud.command.clear()
        server._scheduled()
        assert hud.command.text() == spec.command
        assert not hud.session.active
        assert server.store.schedules()[0][2] > datetime.now()
    finally:
        server.close()


def test_recurring_draft_tracks_reviewed_run_once(hud, tmp_path):
    from datetime import datetime
    from taskdive.schedules import Schedule
    from web.activity import activity

    server = WorkflowLink(hud, tmp_path)
    try:
        start = datetime(2020, 1, 1)
        spec = Schedule(command="Open Calculator", repeat="weekly", start=start)
        server.store.add_schedule(spec, start)
        hud.hide()
        server._scheduled()
        assert {row["status"] for row in activity(server.store, None)} == {"UPCOMING", "PRESENTED"}
        hud.submit()
        hud.session.interrupt()
        rows = activity(server.store, None)
        assert len(rows) == 2
        assert {row["category"] for row in rows} == {"recurring"}
        assert {row["status"] for row in rows} == {"UPCOMING", "INTERRUPTED"}
        assert all(row["next"] for row in rows)
        hud.session.start(spec.command)
        hud.session.interrupt()
        assert activity(server.store, None)[0]["category"] == "now"
    finally:
        server.close()


@pytest.mark.parametrize("app", ["PowerPoint", "Clock", "Settings"])
def test_desktop_failure_records_app_and_step_without_detail(hud, link, qt, app):
    _, store = link
    hud.session.start(f"Open {app} and do private work")
    hud.session.bus.publish(
        ExecutionEvent(
            run_id=hud.session.run_id,
            topic=EventTopic.AGENT_STATE_CHANGED,
            source_agent="desktop",
            payload={"state": AgentState.FAILED.value, "detail": "Step 2 of 3 - private filename"},
        )
    )
    qt.processEvents()
    run, _ = store.get_run_detail(hud.session.run_id)
    assert run.command == app + " task"
    assert run.metadata == {"source": "spotlight", "failed_step": 2, "step_count": 3}
    assert "private" not in str(run)
