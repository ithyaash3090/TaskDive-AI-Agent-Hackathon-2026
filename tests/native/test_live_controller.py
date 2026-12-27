"""Exercise the live command bar with a simulated target and no global hotkeys."""

import sys
import threading
import time
from datetime import datetime, timedelta
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest

from taskdive import AgentState, InMemoryEventBus
from taskdive.agents.camera import CameraPhoto
from taskdive.agents.gmail import GmailMessage
from taskdive.agents.media_controls import MediaRequest
from taskdive.agents.whatsapp import WhatsAppMessage
from taskdive.agents.whatsapp_actions import WhatsAppAction
from taskdive.hud import __main__ as hud_main
from taskdive.hud import desktop
from taskdive.hud.schedule import remaining_time
from taskdive.hud.session import HudSession
from taskdive.hud.spotlight import Spotlight
from taskdive.schedules import REVIEW


def test_desktop_selection_respects_explicit_modes():
    assert hud_main.resolve_hud_mode(desktop_available=True) == "desktop"
    assert hud_main.resolve_hud_mode(desktop_available=True, force_live=True) == "live"
    assert hud_main.resolve_hud_mode(desktop_available=True, force_demo=True) == "demo"


@pytest.fixture
def live_window(qt, monkeypatch, tmp_path):
    monkeypatch.setenv("TASKDIVE_STATE_DIR", str(tmp_path))
    fake_auto = SimpleNamespace(UIAutomationInitializerInThread=nullcontext)
    monkeypatch.setitem(sys.modules, "uiautomation", fake_auto)
    client = MagicMock()
    client.__enter__.return_value.infer_vision_json.return_value.parsed = {
        "steps": [
            {"action": "open", "value": "notepad"},
            {"action": "type", "value": "[TEXT_1]"},
        ]
    }
    monkeypatch.setattr(desktop, "start_language_server", Mock())
    monkeypatch.setattr(desktop, "LlamaServerClient", Mock(return_value=client))
    controller = Mock()
    controller.perform.side_effect = ["Notepad is open", "Text inserted in Notepad"]
    monkeypatch.setattr(desktop, "WindowsDesktop", Mock(return_value=controller))
    window = Spotlight(HudSession(InMemoryEventBus()), live=True)
    window.stop_key = Mock()
    window.stop_key.matches.return_value = False
    window.stop_key.register.return_value = True
    window.controller = desktop.DesktopRunner(window)
    window.present()
    qt.processEvents()
    yield window, controller
    window.close()
    window.deleteLater()
    qt.processEvents()


def wait_for(predicate):
    deadline = time.monotonic() + 4
    while not predicate():
        assert time.monotonic() < deadline
        QTest.qWait(10)


def submit(window):
    window.command.setText("Open Notepad and type secret example")
    QTest.keyClick(window.command, Qt.Key_Return)


@pytest.fixture
def tools_window(live_window):
    window, controller = live_window
    tools = window.controller.tools
    tools.timer.stop()

    def run(text):
        window.command.setText(text)
        QTest.keyClick(window.command, Qt.Key_Return)
        wait_for(lambda: not window.session.active)

    return tools, controller, run


def test_shortcut_creation_listing_and_run(tools_window):
    tools, controller, run = tools_window
    run("When I say study mode, open Chrome and Notepad")
    controller.perform.assert_not_called()
    run("list shortcuts")
    assert tools.panel.rows.topLevelItemCount() == 1
    tools.panel.choose()
    assert tools.window.command.text() == "Run shortcut study mode"
    run("study mode")
    assert [c.args[0].value for c in controller.perform.call_args_list] == [
        "chrome",
        "notepad",
    ]
    run("delete shortcut study mode")
    assert tools.store.shortcuts() == []
    run("undo last task")
    assert tools.window.session.state == AgentState.FAILED
    assert controller.perform.call_count == 2


def test_scheduled_shortcut_and_missed_launch(tools_window):
    tools, controller, run = tools_window
    run("When I say study mode, open Chrome, Notepad, Calculator and VS Code")
    run("Schedule study mode at 9 AM")
    assert tools.store.pending()[0][2:] == (
        "open Chrome, Notepad, Calculator and VS Code",
        1,
    )
    tools.store.query("UPDATE schedule SET due=?", (time.time() - 301,))
    tools.tick()
    assert tools.panel.title.text() == "Missed task"
    assert tools.store.pending() == []
    controller.perform.assert_not_called()


@pytest.mark.parametrize(
    "task, expected",
    [
        ("open camera and take photo", CameraPhoto()),
        ("open whatsapp and text pranav cce", WhatsAppAction("chat", "pranav cce")),
        (
            "Open WhatsApp and text Pranav CCE: See you in class!",
            WhatsAppMessage("Pranav CCE", "See you in class!"),
        ),
        (
            'Open Gmail and send "See you!" to test@example.com with subject "Meeting"',
            GmailMessage("test@example.com", "See you!", "Meeting"),
        ),
        ("Open YouTube and play jazz", MediaRequest("YouTube", "track", "jazz")),
    ],
)
def test_scheduled_desktop_command_runs_once_when_due(tools_window, task, expected):
    tools, controller, _ = tools_window
    section = tools.section
    section.toggle.click()
    section.text.setText(task + " in 10 seconds")
    QTest.keyClick(section.text, Qt.Key_Return)
    key, due, saved, launch = tools.store.pending()[0]
    assert launch and saved == task
    assert 8 < due - time.time() <= 10
    tools.tick()
    controller.perform.assert_not_called()
    tools.store.query("UPDATE schedule SET due=? WHERE id=?", (time.time() - 1, key))
    tools.tick()
    wait_for(lambda: not tools.window.session.active)
    tools.tick()
    controller.perform.assert_called_once_with(expected)
    assert not tools.store.pending()
    assert task not in repr(tools.window.session.bus.history())


@pytest.mark.parametrize(
    "command",
    [
        "Open Camera and take a photo",
        "Calculate 92 * 7",
        "Calculate 18 percent of 4500",
        "Open Excel and create a monthly expense tracker with formulas",
        "Open PowerPoint and create a five-slide presentation about artificial intelligence",
        "Open Clock and set a timer for 10 minutes",
        "Open Settings and enable dark mode",
        "Open Settings and switch to light mode",
        "Open Notepad and write a leave letter for two days",
        "Open Spotify and play Yellow by Coldplay",
        "Open YouTube and play relaxing music",
        "Open Edge and search for TaskDive",
        "Open Edge and play relaxing music on YouTube",
        "2+2",
        "Please launch Calculator and Notepad!",
        'Open Notepad and type "Meet at 5 PM!"',
        'Open Notepad and type "Hello" and save it',
        "Open Notepad and write a poem about the moon",
        "Open Paint and draw a circle",
        "Switch to Notepad and select all",
        "Restore Calculator",
        "Open Chrome and search for TaskDive",
        "In Calculator, click Seven",
        "In the background, in Settings, enable WiFi",
        "Press Windows+D",
        'Open Notes and click New then fill Title with "Hello"',
        "Open Spotify and play jazz",
        "Play jazz on YouTube",
        "Text hello to Alex Smith on WhatsApp",
        'Open Gmail and send "Ready!" to test@example.com with subject "Hello"',
    ],
)
def test_recurring_dispatch_matches_do_now(tools_window, command):
    tools, controller, run = tools_window
    controller.perform.side_effect = None
    controller.perform.return_value = "Done"
    run(command)
    assert tools.window.session.state == AgentState.COMPLETED
    expected = controller.perform.call_args_list.copy()
    assert expected
    controller.perform.reset_mock()
    section = tools.section
    section.toggle.setChecked(True)
    section.text.setText(command)
    section.when.setText("1 minute")
    section.repeat.setCurrentText("Daily")
    section.submit.click()
    assert tools.store.pending()[0][2:] == (command, 1)
    controller.perform.assert_not_called()
    tools.store.query("UPDATE schedule SET due=?", (time.time() - 1,))
    tools.tick()
    wait_for(lambda: not tools.window.session.active)
    tools.tick()
    assert tools.window.session.state == AgentState.COMPLETED
    assert controller.perform.call_args_list == expected
    assert tools.store.pending()[0][1] > time.time()


def test_scheduled_personal_actions_only_change_store_when_due(tools_window):
    tools, controller, run = tools_window
    run("Schedule when I say focus mode, open Calculator and Notepad in 10 minutes")
    assert not tools.store.shortcuts()
    tools.store.query("UPDATE schedule SET due=?", (time.time() - 1,))
    tools.tick()
    wait_for(lambda: not tools.window.session.active)
    assert tools.store.lookup("focus mode") == "open Calculator and Notepad"
    run("Schedule please run shortcut focus mode! in 1 minute")
    assert tools.store.pending()[0][2:] == ("open Calculator and Notepad", 1)
    run("Delete shortcut focus mode")
    assert not tools.store.shortcuts()
    tools.store.query("UPDATE schedule SET due=?", (time.time() - 1,))
    tools.tick()
    wait_for(lambda: not tools.window.session.active)
    assert [c.args[0].value for c in controller.perform.call_args_list] == [
        "calculator",
        "notepad",
    ]


def test_due_context_command_waits_for_enter_and_links_activity(tools_window, tmp_path):
    from taskdive.hud.workflows import WorkflowLink
    from web.activity import activity

    tools, controller, run = tools_window
    window = tools.window
    link = WorkflowLink(window, tmp_path)
    try:
        run("Schedule select all in 1 minute")
        assert tools.store.pending()[0][3] == REVIEW
        window.command.setText("unsaved")
        tools.store.query("UPDATE schedule SET due=?", (time.time() - 1,))
        tools.tick()
        assert window.command.text() == "unsaved"
        window.command.clear()
        tools.tick()
        assert window.command.text() == "select all"
        controller.perform.assert_not_called()
        event = next(
            i for i in activity(link.store, None) if i["category"] == "scheduled"
        )
        assert event["kind"] == "Draft" and event["status"] == "PRESENTED"
        window.last_external_hwnd = 72
        QTest.keyClick(window.command, Qt.Key_Return)
        wait_for(lambda: not window.session.active)
        controller.perform.assert_called_once()
        assert controller.perform.call_args.args[0].hwnd == 72
        rows = [i for i in activity(link.store, None) if i["category"] == "scheduled"]
        assert len(rows) == 1 and rows[0]["status"] == "COMPLETED"
        assert rows[0]["run"] == window.session.run_id
    finally:
        link.close()


def test_review_survives_edit_repeat_and_detaches_on_typing(tools_window):
    tools, controller, _ = tools_window
    section = tools.section
    section.toggle.click()
    section.review.setChecked(True)
    section.text.setText("send hi to Sam")
    section.when.setText("5 minutes")
    section.repeat.setCurrentText("Daily")
    section.submit.click()
    assert not section.review.isChecked()
    tools.panel.edit.click()
    assert section.review.isChecked()
    section.submit.click()
    tools.store.query("UPDATE schedule SET due=?", (time.time() - 1,))
    tools.tick()
    assert tools.window.command.text() == "send hi to Sam"
    assert tools.window.review_run_id
    assert tools.store.pending()[0][3] == REVIEW
    tools.window.command.setText("different command")
    assert tools.window.review_run_id is None
    controller.perform.assert_not_called()


def test_scheduled_message_edit_and_expiry(tools_window):
    tools, controller, run = tools_window
    run("Schedule open WhatsApp and text Pranav CCE in 10 seconds")
    run("List scheduled tasks")
    tools.panel.edit.click()
    tools.section.text.setText("Open WhatsApp and text Pranav CCE: Hi!")
    tools.section.when.setText("20 seconds")
    tools.section.submit.click()
    assert tools.store.pending()[0][2].endswith("Hi!")
    tools.store.query("UPDATE schedule SET due=0")
    tools.tick()
    assert not tools.store.pending()
    controller.perform.assert_not_called()


def test_schedule_dropdown_keyboard_and_history(tools_window):
    tools, controller, run = tools_window
    bar = tools.window
    section = tools.section
    bar.command.setText("unfinished immediate task")
    assert not section.isVisible()
    QTest.keyClick(bar.command, Qt.Key_S, Qt.AltModifier)
    wait_for(section.isVisible)
    assert section.text.hasFocus()
    section.text.setText("Open Calculator")
    QTest.keyClick(section.text, Qt.Key_Return)
    assert section.when.hasFocus()
    section.when.setText("15 minutes")
    QTest.keyClick(section.when, Qt.Key_Return)
    key, due, task, launch = tools.store.pending()[0]
    assert task == "Open Calculator" and launch
    assert 895 < due - time.time() <= 900
    assert tools.panel.rows.topLevelItem(0).data(0, Qt.UserRole) == key
    assert section.countdown.isActive()
    QTest.keyClick(section.text, Qt.Key_Escape)
    assert not section.isVisible() and not section.countdown.isActive()
    assert bar.command.hasFocus()
    QTest.keyClick(bar.command, Qt.Key_Up)
    assert bar.command.text() == "Schedule in 15 minutes, Open Calculator"
    QTest.keyClick(bar.command, Qt.Key_Down)
    assert bar.command.text() == "unfinished immediate task"
    controller.perform.assert_not_called()
    run("Open Calculator")
    controller.perform.assert_called_once()


def test_repeat_controls_edit_cancel_and_draft(tools_window):
    tools, controller, _ = tools_window
    section = tools.section
    section.toggle.click()
    assert section.repeat.currentText() == "Never"
    assert section.days.isHidden()
    section.reminder.click()
    section.text.setText("Water plants")
    section.when.setText("in 10 seconds")
    section.repeat.setCurrentText("Custom")
    assert section.days.isVisible()
    section.days.setValue(3)
    section.submit.click()
    assert section.repeat.currentText() == "Never"
    assert "Every 3 days" in tools.panel.rows.topLevelItem(0).text(0)
    section.repeat.setCurrentText("Weekly")
    tools.panel.edit.click()
    assert section.repeat.currentText() == "Custom" and section.days.value() == 3
    section.repeat.setCurrentText("Daily")
    section.submit.click()
    assert section.repeat.currentText() == "Weekly"
    assert "Daily" in tools.panel.rows.topLevelItem(0).text(0)
    tools.panel.action.click()
    assert not tools.store.pending()
    controller.perform.assert_not_called()


@pytest.mark.parametrize("reminder", [True, False])
def test_repeat_automatic_dispatch(tools_window, monkeypatch, reminder):
    tools, controller, _ = tools_window
    section = tools.section
    section.toggle.click()
    if reminder:
        section.reminder.click()
    section.text.setText(
        "Stretch" if reminder else "Open WhatsApp and text Pranav CCE: Hi"
    )
    section.when.setText("in 10 seconds")
    section.repeat.setCurrentText("Every hour")
    section.submit.click()
    key, due, task, launch = tools.store.pending()[0]
    monkeypatch.setattr("taskdive.hud.personal.time.time", lambda: due + 1)
    tools.tick()
    wait_for(lambda: not tools.window.session.active)
    tools.tick()
    if reminder:
        assert "Stretch" in tools.panel.rows.topLevelItem(0).text(0)
        controller.perform.assert_not_called()
    else:
        controller.perform.assert_called_once_with(WhatsAppMessage("Pranav CCE", "Hi"))
    assert tools.store.pending() == [(key, due + 3600, task, launch)]


def test_schedule_inline_edit_cancel_and_draft(tools_window):
    tools, controller, _ = tools_window
    section = tools.section
    section.toggle.click()
    section.reminder.click()
    section.text.setText("Review notes")
    section.when.setText("tomorrow at 10 AM")
    section.submit.click()
    key, original, task, launch = tools.store.pending()[0]
    assert task == "Review notes" and not launch
    assert "Review notes" not in repr(tools.window.session.bus.history())
    section.text.setText("Open Chrome")
    tools.panel.edit.click()
    assert section.editing == key and section.reminder.isChecked()
    section.when.setText("2025-02-30 at 8 AM")
    section.submit.click()
    assert section.feedback.isVisible() and tools.store.pending()[0][1] == original
    future = (datetime.now() + timedelta(days=4)).replace(microsecond=0)
    section.when.setText(future.strftime("%Y-%m-%d at %H:%M:%S"))
    section.submit.click()
    assert tools.store.pending() == [(key, future.timestamp(), task, 0)]
    assert section.text.text() == "Open Chrome"
    tools.panel.action.click()
    assert not tools.store.pending()
    assert not section.countdown.isActive()
    assert section.text.text() == "Open Chrome"
    controller.perform.assert_not_called()


def test_schedule_countdown_preserves_selection_and_edit(tools_window, monkeypatch):
    tools, controller, run = tools_window
    run("Remind me to leave in 2 minutes")
    run("Schedule open Calculator in 10 minutes")
    tools.section.toggle.click()
    tree = tools.panel.rows
    row = tree.topLevelItem(1)
    tree.setCurrentItem(row)
    QTest.keyClick(tree, Qt.Key_Return)
    due = row.data(1, Qt.UserRole)
    tools.section.when.setText("9 pm")
    monkeypatch.setattr("taskdive.hud.schedule.time.time", lambda: due - 9.5)
    tools.section.update_remaining()
    assert row.text(1).endswith("10s left")
    assert tree.topLevelItem(0).text(1).endswith("Due now")
    assert tree.currentItem() is row and tools.section.when.text() == "9 pm"
    assert tools.section.editing == row.data(0, Qt.UserRole)
    controller.perform.assert_not_called()


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (-5, "Due now"),
        (1, "1s left"),
        (62, "1m 02s left"),
        (3700, "1h 01m left"),
        (90000, "1d 1h left"),
    ],
)
def test_schedule_remaining_time(seconds, expected):
    assert remaining_time(seconds) == expected


def test_invalid_scheduled_action_never_runs_now(tools_window):
    tools, controller, _ = tools_window
    section = tools.section
    section.toggle.click()
    section.text.setText("send hi to Sam")
    section.when.setText("5 minutes")
    section.submit.click()
    assert section.feedback.isVisible()
    assert not tools.store.pending()
    section.now.click()
    section.toggle.click()
    assert section.text.text() == "send hi to Sam"
    controller.perform.assert_not_called()


def test_cancel_from_panel_and_clear_on_hide(tools_window):
    tools, controller, run = tools_window
    run("Remind me to pack in 10 minutes")
    run("Remind me to leave in 30 minutes")
    run("list scheduled tasks")
    tools.panel.choose()
    assert [row[2] for row in tools.store.pending()] == ["leave"]
    tools.window.hide()
    assert tools.panel.rows.topLevelItemCount() == 0
    controller.perform.assert_not_called()


def test_due_reminder_and_undo(tools_window):
    tools, controller, run = tools_window
    run("Remind me to finish private report in 2 hours")
    run("list reminders")
    assert tools.panel.rows.topLevelItemCount() == 1
    assert "private report" not in repr(tools.window.session.bus.history())
    run("undo what you just did")
    assert not tools.store.pending()
    run("Remind me to call Mom in 30 minutes")
    tools.store.query("UPDATE schedule SET due=0")
    tools.tick()
    assert "call Mom" in tools.panel.rows.topLevelItem(0).text(0)
    assert not tools.store.pending()
    controller.perform.assert_not_called()


def test_scheduled_launch_only_runs_once_and_preserves_draft(tools_window):
    tools, controller, run = tools_window
    run("schedule open calculator in 5 minutes")
    tools.store.query("UPDATE schedule SET due=?", (time.time() - 1,))
    tools.window.command.setText("an unfinished command")
    tools.tick()
    controller.perform.assert_not_called()
    tools.window.command.clear()
    tools.tick()
    wait_for(lambda: not tools.window.session.active)
    tools.tick()
    controller.perform.assert_called_once()
    assert controller.perform.call_args.args[0].value == "calculator"
    assert not tools.store.pending()


@pytest.mark.parametrize("scheduled", [False, True])
def test_file_search_displays_local_results_only(tools_window, monkeypatch, tmp_path, scheduled):
    tools, controller, run = tools_window
    path = tmp_path / "Confidential project.pptx"
    path.touch()
    monkeypatch.setattr(
        desktop, "find_files", lambda *args: ([(path, time.time())], False)
    )
    command = "Find the presentation I edited yesterday"
    if scheduled:
        run(f"Schedule {command} in 1 minute")
        tools.store.query("UPDATE schedule SET due=?", (time.time() - 1,))
        tools.tick()
        wait_for(lambda: not tools.window.session.active)
    else:
        run(command)
    assert tools.panel.rows.isVisible()
    assert tools.panel.rows.topLevelItem(0).text(0) == str(path)
    assert path.name not in repr(tools.window.session.bus.history())
    controller.perform.assert_not_called()


def test_notepad_topic_starts_local_model_before_opening_editor(live_window):
    window, controller = live_window
    fallback = Mock()
    window.controller.vision_fallback = fallback
    fallback.ensure_vlm_ready.side_effect = controller.perform.assert_not_called
    window.command.setText("say about virat kohli in notepad")
    QTest.keyClick(window.command, Qt.Key_Return)
    wait_for(lambda: not window.session.active)
    assert window.session.state == AgentState.COMPLETED
    fallback.ensure_vlm_ready.assert_called_once_with()
    fallback.run_sync.assert_not_called()
    assert controller.perform.call_args.args[0] == desktop.NotepadWriteRequest(
        "write a short paragraph about virat kohli"
    )


@pytest.mark.parametrize("fail_save", [False, True])
def test_note_workflow_stops_before_send_on_save_failure(live_window, fail_save):
    from taskdive.agents.in_app import NewNote

    window, controller = live_window
    controller.perform.side_effect = [
        "Opened", "Written",
        desktop.DesktopError("Save failed.") if fail_save else "Saved",
        "Submitted",
    ]
    fallback = Mock()
    window.controller.vision_fallback = fallback
    window.command.setText("say about Kohli in Notepad save the file and send that file to Pranav CCE")
    QTest.keyClick(window.command, Qt.Key_Return)
    wait_for(lambda: not window.session.active)
    calls = [call.args[0] for call in controller.perform.call_args_list]
    assert calls[0] == NewNote()
    assert isinstance(calls[1], desktop.NotepadWriteRequest)
    assert calls[2] == desktop.SaveNote()
    if fail_save:
        assert len(calls) == 3
        assert window.session.state == AgentState.FAILED
    else:
        assert calls[3:] == [desktop.SendNote("Pranav CCE")]
        assert window.session.state == AgentState.COMPLETED
    assert "Pranav" not in repr(window.session.bus.history())
    fallback.run_sync.assert_not_called()


def test_live_enter_dispatches_and_hides_literal_from_bus(live_window):
    window, controller = live_window
    assert window.compare.isHidden()
    submit(window)
    wait_for(lambda: not window.session.active)
    assert window.session.state == AgentState.COMPLETED
    assert [call.args[0].action for call in controller.perform.call_args_list] == [
        "open",
        "type",
    ]
    assert "secret example" not in repr(window.session.bus.history())
    assert window.trail.text() == "Text inserted in Notepad"
    window.stop_key.release.assert_called()


def test_direct_gmail_send_is_local_and_private(live_window):
    window, controller = live_window
    window.controller.vision_fallback = Mock()
    controller.perform.side_effect = ["Gmail confirmed the message was sent"]
    window.command.setText("open gmail and send private note to someone@example.com")
    QTest.keyClick(window.command, Qt.Key_Return)
    wait_for(lambda: not window.session.active)
    assert window.session.state == AgentState.COMPLETED
    controller.perform.assert_called_once()
    request = controller.perform.call_args.args[0]
    assert (request.recipient, request.text) == ("someone@example.com", "private note")
    window.controller.vision_fallback.run_sync.assert_not_called()
    assert window.session.pending is None
    history = repr(window.session.bus.history())
    assert "someone@example.com" not in history and "private note" not in history


def test_direct_whatsapp_send_is_local_and_private(live_window):
    window, controller = live_window
    window.controller.vision_fallback = Mock()
    controller.perform.side_effect = ["Message submitted to WhatsApp"]
    window.command.setText("send private greeting to Alex T in whatsap")
    QTest.keyClick(window.command, Qt.Key_Return)
    wait_for(lambda: not window.session.active)
    assert window.session.state == AgentState.COMPLETED
    controller.perform.assert_called_once()
    message = controller.perform.call_args.args[0]
    assert (message.recipient, message.text) == ("Alex T", "private greeting")
    window.controller.vision_fallback.run_sync.assert_not_called()
    assert window.session.pending is None
    history = repr(window.session.bus.history())
    assert "Alex T" not in history and "private greeting" not in history


@pytest.mark.parametrize(
    "command",
    [
        "Delete my last message to Alex M on WhatsApp",
        "WhatsApp video call Alex M",
        "Archive Alex M on WhatsApp",
        "Check WhatsApp status",
        "In Paint, click Brushes",
        "Paint app draw a circle",
        "Open GitHub and search for TaskDive",
        "Open Calculator and click Open Navigation then click Close Navigation",
        "open Spotify and play Sunrise by Example",
    ],
)
def test_explicit_controls_run_locally_without_model_or_second_prompt(live_window, command):
    window, controller = live_window
    window.controller.vision_fallback = Mock()
    controller.perform.side_effect = ["Command requested"]
    window.command.setText(command)
    QTest.keyClick(window.command, Qt.Key_Return)
    wait_for(lambda: not window.session.active)
    controller.perform.assert_called_once()
    assert window.session.state == AgentState.COMPLETED
    assert window.session.pending is None
    assert "Alex M" not in repr(window.session.bus.history())
    window.controller.vision_fallback.run_sync.assert_not_called()


def test_hybrid_continuation_binds_before_planning(live_window, monkeypatch):
    window, controller = live_window
    fallback = Mock()
    window.controller.vision_fallback = fallback
    bound = Mock()

    def bind(app_desktop, app):
        assert app_desktop is controller and app == "YouTube"
        app_desktop.hwnd = 135
        return bound

    monkeypatch.setattr(desktop, "AppInput", bind)
    window.command.setText("Open YouTube and change the theme")
    QTest.keyClick(window.command, Qt.Key_Return)
    wait_for(lambda: fallback.run_sync.called)
    controller.perform.assert_not_called()
    fallback.run_sync.assert_called_once_with(
        window.session.run_id, "change the theme", target_hwnd=135, app_input=bound
    )
    assert window.session.state != AgentState.COMPLETED
    window.session.interrupt()


def test_failed_escape_registration_prevents_all_actions(live_window):
    window, controller = live_window
    window.stop_key.register.return_value = False
    submit(window)
    wait_for(lambda: not window.session.active)
    assert window.session.state == AgentState.FAILED
    assert window.isVisible()
    controller.perform.assert_not_called()


def test_cancel_between_steps_suppresses_later_input(live_window):
    window, controller = live_window
    stopped = threading.Event()

    def first_step(step):
        assert window.controller.stop.wait(3)
        stopped.set()
        return "First step"

    controller.perform.side_effect = first_step
    submit(window)
    wait_for(lambda: controller.perform.called)
    window.session.interrupt()
    wait_for(stopped.is_set)
    assert window.session.state == AgentState.INTERRUPTED
    assert controller.perform.call_count == 1


def test_hybrid_runner_escalates_unsupported_command_before_execution(qt, monkeypatch):
    fake_auto = SimpleNamespace(UIAutomationInitializerInThread=nullcontext)
    monkeypatch.setitem(sys.modules, "uiautomation", fake_auto)
    monkeypatch.setattr(desktop, "start_language_server", Mock())
    fallback = Mock()

    def fake_run_sync(run_id, command, target_hwnd=None):
        window.session.bus.publish(
            desktop.ExecutionEvent(
                topic=desktop.EventTopic.AGENT_STATE_CHANGED,
                run_id=run_id,
                source_agent="live",
                payload={"state": AgentState.COMPLETED.value},
            )
        )

    fallback.run_sync.side_effect = fake_run_sync

    window = Spotlight(HudSession(InMemoryEventBus()), live=True)
    window.stop_key = Mock()
    window.stop_key.matches.return_value = False
    window.stop_key.register.return_value = True
    window.controller = desktop.DesktopRunner(window, vision_fallback=fallback)
    assert window.mode.text() == "Hybrid (Local NLP + Vision)"

    window.command.setText("send a whatsapp message saying hello")
    QTest.keyClick(window.command, Qt.Key_Return)
    wait_for(lambda: not window.session.active)

    assert window.session.state == AgentState.COMPLETED
    fallback.run_sync.assert_called_once()
    window.close()
    window.deleteLater()
    qt.processEvents()


def test_hybrid_runner_does_not_escalate_after_desktop_execution_starts(qt, monkeypatch):
    fake_auto = SimpleNamespace(UIAutomationInitializerInThread=nullcontext)
    monkeypatch.setitem(sys.modules, "uiautomation", fake_auto)
    client = MagicMock()
    client.__enter__.return_value.infer_vision_json.return_value.parsed = {
        "steps": [{"action": "open", "value": "notepad"}]
    }
    monkeypatch.setattr(desktop, "start_language_server", Mock())
    monkeypatch.setattr(desktop, "LlamaServerClient", Mock(return_value=client))
    controller = Mock()
    controller.perform.side_effect = desktop.DesktopError("Focus changed mid-run")
    monkeypatch.setattr(desktop, "WindowsDesktop", Mock(return_value=controller))
    fallback = Mock()

    window = Spotlight(HudSession(InMemoryEventBus()), live=True)
    window.stop_key = Mock()
    window.stop_key.matches.return_value = False
    window.stop_key.register.return_value = True
    window.controller = desktop.DesktopRunner(window, vision_fallback=fallback)

    window.command.setText("open notepad")
    QTest.keyClick(window.command, Qt.Key_Return)
    wait_for(lambda: not window.session.active)

    assert window.session.state == AgentState.FAILED
    assert "Focus changed mid-run" in window.trail.text()
    fallback.run_sync.assert_not_called()
    window.close()
    window.deleteLater()
    qt.processEvents()


def test_app_launch_error_shows_clear_message_instead_of_generic_exception(qt, monkeypatch):
    fake_auto = SimpleNamespace(UIAutomationInitializerInThread=nullcontext)
    monkeypatch.setitem(sys.modules, "uiautomation", fake_auto)
    monkeypatch.setattr(
        desktop,
        "desktop_steps",
        Mock(side_effect=desktop.AppLaunchError("No matching IMAGE file found in Desktop.")),
    )

    window = Spotlight(HudSession(InMemoryEventBus()), live=True)
    window.stop_key = Mock()
    window.stop_key.matches.return_value = False
    window.stop_key.register.return_value = True
    window.controller = desktop.DesktopRunner(window, vision_fallback=None)

    window.command.setText("open any image in desktop")
    QTest.keyClick(window.command, Qt.Key_Return)
    wait_for(lambda: not window.session.active)

    assert window.session.state == AgentState.FAILED
    assert "No matching IMAGE file found in Desktop." in window.trail.text()
    assert "AppLaunchError" not in window.trail.text()
    window.close()
    window.deleteLater()
    qt.processEvents()


@pytest.mark.parametrize("phrase", ["Don't launch Paint", "How do I open Notepad?", "Open Excel or Word"])
def test_hybrid_does_not_retry_negations_questions_or_ambiguous_targets(live_window, phrase):
    window, controller = live_window
    fallback = Mock()
    window.controller.vision_fallback = fallback
    window.command.setText(phrase)
    QTest.keyClick(window.command, Qt.Key_Return)
    wait_for(lambda: not window.session.active)
    assert window.session.state == AgentState.FAILED
    controller.perform.assert_not_called()
    fallback.run_sync.assert_not_called()


def test_dropdown_activity_sync(tools_window, tmp_path):
    from taskdive.hud.workflows import WorkflowLink
    from web.activity import activity

    tools, controller, run = tools_window
    link = WorkflowLink(tools.window, tmp_path)
    try:
        run("Open Notepad")
        assert activity(link.store, None)[0]["category"] == "now"
        section = tools.section
        section.toggle.click()
        section.text.setText("Open Calculator")
        section.when.setText("in 1 minute")
        section.repeat.setCurrentText("Daily")
        section.submit.click()
        assert any(item["status"] == "UPCOMING" for item in activity(link.store, None))
        tools.store.query("UPDATE schedule SET due=?", (time.time() - 1,))
        tools.tick()
        wait_for(lambda: not tools.window.session.active)
        rows = activity(link.store, None)
        assert len(rows) == 3
        scheduled = next(item for item in rows if item.get("run") and item["category"] == "recurring")
        assert scheduled["status"] == "COMPLETED"
        assert scheduled["repeat"] == "Daily" and scheduled["next"]
        assert controller.perform.call_count == 2
    finally:
        link.close()


def test_do_now_camera_photo(tools_window):
    _, controller, run = tools_window
    run("open camera and take photo")
    controller.perform.assert_called_once_with(CameraPhoto())


@pytest.mark.parametrize("frequency", [None, "Never", "Daily"])
def test_hybrid_goals_keep_full_request_in_all_run_modes(
    tools_window, monkeypatch, frequency
):
    tools, controller, run = tools_window
    window = tools.window
    fallback = Mock()
    window.controller.vision_fallback = fallback
    bound = Mock()

    def bind(app_desktop, app):
        assert app_desktop is controller and app == "Studio"
        app_desktop.hwnd = 135
        return bound

    monkeypatch.setattr(desktop, "AppInput", bind)
    goal = "go to Layout then change theme to dark then turn off Smart Guides"
    command = "Open Studio and " + goal
    if frequency is None:
        window.command.setText(command)
        window.submit()
    else:
        section = tools.section
        section.toggle.click()
        section.text.setText(command)
        section.when.setText("1 minute")
        section.repeat.setCurrentText(frequency)
        section.submit.click()
        assert tools.store.pending()[0][2:] == (command, 1)
        tools.store.query("UPDATE schedule SET due=?", (time.time() - 1,))
        tools.tick()
        assert bool(tools.store.pending()) == (frequency == "Daily")
    wait_for(lambda: fallback.run_sync.called)
    fallback.run_sync.assert_called_once_with(
        window.session.run_id, goal, target_hwnd=135, app_input=bound
    )
    controller.perform.assert_not_called()
    assert window.session.state != AgentState.COMPLETED
    window.session.interrupt()


def test_control_continuation_only_runs_unfinished_steps(live_window, monkeypatch):
    window, controller = live_window
    fallback = Mock()
    window.controller.vision_fallback = fallback
    bound = Mock()
    monkeypatch.setattr(desktop, "AppInput", Mock(return_value=bound))

    def perform(step):
        missing = desktop.MissingNavigationTarget(Mock(), None)
        missing.remaining = step.controls[1:]
        raise missing

    controller.perform.side_effect = perform
    window.command.setText(
        "Open Studio and click Layout then enable Guides then disable Sounds"
    )
    window.submit()
    wait_for(lambda: fallback.run_sync.called)
    controller.perform.assert_called_once()
    assert fallback.run_sync.call_args.args[1] == "enable Guides then disable Sounds"
    assert window.session.state != AgentState.COMPLETED
    window.session.interrupt()
