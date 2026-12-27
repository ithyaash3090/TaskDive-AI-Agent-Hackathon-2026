import os
import sqlite3
import threading
from datetime import datetime, timedelta
from unittest.mock import Mock

import pytest

from taskdive.agents import task_undo
from taskdive.agents.desktop_language import DesktopError, RejectedCommand
from taskdive.agents.personal import (
    PersonalStore,
    ScheduledCommand,
    app_steps,
    file_query,
    find_files,
    parse_schedule,
    schedule_task,
    schedule_time,
)
from taskdive.agents.task_undo import NoteUndo, WindowUndo
from taskdive.agents.whatsapp import WhatsAppMessage
from taskdive.enclave import PIIEnclave
from taskdive.schedules import REVIEW, Recurrence


NOW = datetime(2026, 12, 27, 14, 0)


@pytest.mark.parametrize(
    "command,minutes,launch",
    [
        ("Remind me to submit my assignment at 6 PM", 240, False),
        ("remind me in 20 minutes to submit my assignment", 20, False),
        ("Remind me tomorrow at 8:30 am to submit my assignment", 1110, False),
        ("set a reminder for submit my assignment at 9:00", 1140, False),
        ("schedule open Notepad in 5 mins", 5, True),
        ("schedule at 14:05 open Notepad", 5, True),
        ("schedule open Notepad on 2026-12-28 at 08:30", 1110, True),
        ("remind me to submit my assignment at 8:30 AM on 2026-12-28", 1110, False),
    ],
)
def test_times(command, minutes, launch):
    due, task, is_launch = parse_schedule(command, NOW)
    assert due == NOW + timedelta(minutes=minutes)
    assert task == ("open Notepad" if launch else "submit my assignment")
    assert is_launch == launch


@pytest.mark.parametrize(
    "command",
    [
        "schedule send hi to Sam in 2 hours",
        "schedule open notepad and send it at 5 pm",
        "schedule open WhatsApp and text Pranav CCE: in 10 seconds",
        "schedule open WhatsApp and text Pranav CCE in 10 seconds in 10 seconds",
        "schedule open Gmail and send to test@example.com in 10 seconds",
        "schedule select all at 6 pm",
        "remind me to eat at 25:00",
        "remind me to eat today at 10 am",
        "remind me to eat in 0 minutes",
        "remind me at 9 am",
        "remind me to leave on 2027-02-29 at 12:00",
        "schedule open Calculator on 2026-12-26 at 9 am",
    ],
)
def test_invalid_schedule(command):
    with pytest.raises(RejectedCommand):
        parse_schedule(command, NOW)


@pytest.mark.parametrize(
    "request_text",
    [
        'Open WhatsApp and send "Meet me in class!" to Pranav CCE',
        'Open WhatsApp and text Pranav CCE "Meet me in class!"',
        "Open WhatsApp and text Pranav CCE saying Meet me in class!",
        "Text Pranav CCE: Meet me in class! on WhatsApp",
    ],
)
def test_scheduled_whatsapp_preserves_literal_and_contact(request_text):
    _, task, _ = parse_schedule(f"Schedule in 10 seconds, {request_text}", NOW)
    assert ScheduledCommand(task).plan(PIIEnclave()) == [
        WhatsAppMessage("Pranav CCE", "Meet me in class!")
    ]


@pytest.mark.parametrize(
    "command",
    [
        "Select all",
        "Scroll down",
        "Zoom in",
        "Copy",
        "Next tab",
        "Pause",
        "Click Settings",
        "In this app, click Settings",
        "Type Hello",
        "Clear text",
        "Undo that",
        "Cancel task #4",
        "Delete shortcut focus",
        "Remind me to submit my work in 10 minutes",
    ],
)
def test_context_and_state_dependent_actions_need_review(command):
    assert schedule_task(command) == (command, REVIEW)


def test_review_is_explicit_for_implicit_message_and_survives_restart(tmp_path):
    path = tmp_path / "personal.sqlite3"
    command = "send hi to Sam"
    with pytest.raises(RejectedCommand):
        schedule_task(command)
    PersonalStore(path).schedule(NOW, *schedule_task(command, review=True))
    store = PersonalStore(path)
    (job,) = store.jobs()
    assert job[2:4] == (command, REVIEW)
    assert store.claim(job, NOW.timestamp() + 300)
    assert store.query("SELECT status FROM occurrences") == [("MISSED",)]


def test_schedule_preserves_explicit_whatsapp_targets():
    command = "Text hello to Alex Smith on WhatsApp"
    assert ScheduledCommand(command).plan(PIIEnclave()) == [
        WhatsAppMessage("Alex Smith", "hello")
    ]
    with pytest.raises(RejectedCommand):
        schedule_task("Open WhatsApp and text Alex in 10 minutes")


def test_scheduled_typing_rebuilds_tokens_after_restart(tmp_path):
    path = tmp_path / "tools.db"
    PersonalStore(path).schedule(
        *parse_schedule(
            'Schedule open Notepad and type "private text!" in 10 seconds', NOW
        )
    )
    _, _, task, _ = PersonalStore(path).pending()[0]
    enclave = PIIEnclave()
    steps = ScheduledCommand(task).plan(enclave)
    assert [step.action for step in steps] == ["open", "type"]
    assert enclave.vault.detokenize(steps[-1].value) == "private text!"


def test_when_field():
    assert schedule_time("6 PM", NOW) == NOW.replace(hour=18)
    assert schedule_time("15 minutes", NOW) == NOW + timedelta(minutes=15)
    assert schedule_time("2027-01-02 09:05:12", NOW) == datetime(2027, 1, 2, 9, 5, 12)
    with pytest.raises(RejectedCommand):
        schedule_time("2026-15-01 at 9 AM", NOW)


def test_upgrade_existing_schedule_and_claim_once(tmp_path):
    path = tmp_path / "personal.sqlite3"
    db = sqlite3.connect(path)
    db.execute(
        "CREATE TABLE schedule(id INTEGER PRIMARY KEY, due REAL, task TEXT, launch INTEGER)"
    )
    db.execute("INSERT INTO schedule VALUES(1, 1, 'old reminder', 0)")
    db.commit()
    db.close()
    store = PersonalStore(path)
    (job,) = store.jobs()
    assert job == (1, 1, "old reminder", 0, None)
    assert store.claim(job, NOW.timestamp())
    assert not store.claim(job, NOW.timestamp())
    assert not store.pending()


def test_recurring_claim_after_restart_skips_backlog_and_preserves_month_end(tmp_path):
    store = PersonalStore(tmp_path / "personal.sqlite3")
    start = datetime(2028, 1, 31, 9, 15, 12)
    rule = Recurrence(start=start, repeat="monthly")
    entry = store.schedule(start, "Open Calculator", True, recurrence=rule)
    (job,) = store.jobs()
    restarted = PersonalStore(store.path)
    assert not restarted.claim(job, start.timestamp() - 1)
    assert restarted.claim(job, start.timestamp())
    assert not store.claim(job, start.timestamp())
    (feb,) = restarted.jobs()
    assert datetime.fromtimestamp(feb[1]) == datetime(2028, 2, 29, 9, 15, 12)
    assert restarted.claim(feb, feb[1])
    (march,) = restarted.jobs()
    assert datetime.fromtimestamp(march[1]) == datetime(2028, 3, 31, 9, 15, 12)
    assert restarted.claim(march, datetime(2028, 6, 30, 12).timestamp())
    assert datetime.fromtimestamp(store.pending()[0][1]) == datetime(
        2028, 7, 31, 9, 15, 12
    )
    store.remove(entry)
    assert restarted.pending() == []


def test_persist_and_cancel(tmp_path):
    store = PersonalStore(tmp_path / "tools.db")
    reminder = store.schedule(NOW, "private", False)
    shortcut = store.define("Study mode", "open Chrome, VS Code and Notepad")
    with pytest.raises(RejectedCommand):
        store.define("STUDY MODE", "open Calculator")
    again = PersonalStore(store.path)
    assert again.pending() == [(reminder.key, NOW.timestamp(), "private", 0)]
    assert [s.value for s in app_steps(again.lookup("Study Mode"))] == [
        "chrome",
        "code",
        "notepad",
    ]
    again.remove(reminder)
    again.remove(shortcut)
    assert not store.pending() and not store.shortcuts()
    with pytest.raises(RejectedCommand):
        again.remove(reminder)


@pytest.mark.parametrize(
    "task",
    [
        "open notepad and send hi",
        "open powershell",
        "open ../file",
        "open chrome then close chrome",
        "delete all",
        "open http://example.com",
    ],
)
def test_shortcut_rejects_unknown_targets(task):
    with pytest.raises(RejectedCommand):
        app_steps(task)


def test_search_by_type_modification_date_and_folder(tmp_path):
    root = tmp_path / "documents"
    folder = root / "courses"
    folder.mkdir(parents=True)
    for name, age in [
        ("Physics final.pptx", 1),
        ("Physics 2.pptx", 3),
        ("Physics final.pdf", 1),
    ]:
        path = folder / name
        path.write_text("not indexed")
        stamp = (NOW - timedelta(days=age)).timestamp()
        os.utime(path, (stamp, stamp))

    def folders(key):
        return [tmp_path / key]

    stop = threading.Event()
    for query, expected in [
        ("Find the presentation I edited yesterday", ["Physics final.pptx"]),
        ("find physics slides in documents", ["Physics final.pptx", "Physics 2.pptx"]),
        ("find pdfs in downloads", []),
        ("find the latest PDF", ["Physics final.pdf"]),
        (
            "find files called final in documents",
            ["Physics final.pdf", "Physics final.pptx"],
        ),
    ]:
        found, limited = find_files(file_query(query, NOW), stop, folders)
        assert sorted(p.name for p, _ in found) == sorted(expected)
        assert not limited
    assert file_query("search for music on YouTube", NOW) is None
    stop.set()
    assert find_files(file_query("find pdfs", NOW), stop, folders) == ([], False)


@pytest.mark.parametrize("changed", ["window", "editor", "text", "none"])
def test_verified_text_undo(monkeypatch, changed):
    desktop = Mock()
    desktop.identify.return_value = "notepad"
    desktop.auto.ControlFromHandle.return_value.ProcessId = (
        99 if changed == "window" else 42
    )
    editor = desktop.notepad_editor.return_value
    editor.NativeWindowHandle = 3 if changed == "editor" else 2
    read = editor.GetTextPattern.return_value.DocumentRange.GetText
    read.side_effect = [
        "edited" if changed == "text" else "hello world",
        "hello world",
        "hello",
    ]
    desktop.wait.side_effect = lambda condition, _: condition()
    monkeypatch.setattr(task_undo, "_focus_win32_window", Mock())
    win = Mock()
    monkeypatch.setattr(task_undo.ctypes, "windll", win, raising=False)
    undo = NoteUndo(1, 42, 2, "hello", "hello world")
    send = win.user32.SendMessageTimeoutW
    if changed == "none":
        assert "Restored" in undo.restore(desktop)
        assert send.call_count == 2
        assert send.call_args.args[3].value == "hello"
    else:
        with pytest.raises(DesktopError):
            undo.restore(desktop)
        send.assert_not_called()


def test_undo_never_moves_a_manually_changed_window(monkeypatch):
    desktop = Mock()
    desktop.auto.ControlFromHandle.return_value.ProcessId = 42
    monkeypatch.setattr(task_undo, "placement", lambda hwnd: b"changed")
    with pytest.raises(DesktopError):
        WindowUndo(5, 42, b"before", b"after").restore(desktop)


def test_window_restore_verifies_original_position(monkeypatch):
    desktop = Mock()
    desktop.auto.ControlFromHandle.return_value.ProcessId = 42
    before = bytes(task_undo.Placement())
    monkeypatch.setattr(task_undo, "placement", Mock(side_effect=[b"after", before]))
    win = Mock()
    monkeypatch.setattr(task_undo.ctypes, "windll", win, raising=False)
    desktop.wait.side_effect = lambda condition, _: condition()
    result = WindowUndo(5, 42, before, b"after").restore(desktop)
    assert "Restored" in result
    win.user32.SetWindowPlacement.assert_called_once()
    assert task_undo.placement.call_count == 2
