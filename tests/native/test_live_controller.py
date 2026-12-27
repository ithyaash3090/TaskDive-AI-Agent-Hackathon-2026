"""Exercise the live command bar with a simulated target and no global hotkeys."""

import sys
import threading
import time
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest

from taskdive import AgentState, InMemoryEventBus
from taskdive.hud import __main__ as hud_main
from taskdive.hud import desktop
from taskdive.hud.session import HudSession
from taskdive.hud.spotlight import Spotlight


def test_desktop_selection_respects_explicit_modes():
    assert hud_main.resolve_hud_mode(desktop_available=True) == "desktop"
    assert hud_main.resolve_hud_mode(desktop_available=True, force_live=True) == "live"
    assert hud_main.resolve_hud_mode(desktop_available=True, force_demo=True) == "demo"


@pytest.fixture
def live_window(qt, monkeypatch):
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
