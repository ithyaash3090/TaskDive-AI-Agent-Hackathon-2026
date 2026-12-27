"""Tests for desktop keyboard shortcuts, chains, safety blocks, and execution."""

import threading
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from taskdive.agents import windows_desktop
from taskdive.agents.desktop_language import RejectedCommand
from taskdive.agents.in_app import desktop_steps
from taskdive.agents.shortcuts import ShortcutRequest, normalize_hotkey, parse_shortcut
from taskdive.enclave import PIIEnclave


@pytest.mark.parametrize(
    ("command", "expected_keys"),
    [
        ("ctrl+s", ["ctrl+s"]),
        ("ctrl + s", ["ctrl+s"]),
        ("press ctrl s", ["ctrl+s"]),
        ("ctlr + c", ["ctrl+c"]),
        ("ctrl + v", ["ctrl+v"]),
        ("alt + f4", ["alt+f4"]),
        ("alt f4", ["alt+f4"]),
        ("save", ["ctrl+s"]),
        ("save the file", ["ctrl+s"]),
        ("paste", ["ctrl+v"]),
        ("copy and paste", ["ctrl+c", "ctrl+v"]),
        ("select all and copy", ["ctrl+a", "ctrl+c"]),
        ("copy all", ["ctrl+a", "ctrl+c"]),
        ("cut", ["ctrl+x"]),
        ("find in page", ["ctrl+f"]),
        ("find and replace", ["ctrl+h"]),
        ("refresh page", ["ctrl+r"]),
        ("reopen closed tab", ["ctrl+shift+t"]),
        ("new incognito window", ["ctrl+shift+n"]),
        ("fullscreen", ["f11"]),
        ("close window", ["alt+f4"]),
        ("show desktop", ["win+d"]),
        ("clipboard history", ["win+v"]),
        ("snipping tool", ["win+shift+s"]),
        ("rename file", ["f2"]),
        ("switch window", ["alt+tab"]),
        ("press esc", ["esc"]),
    ],
)
def test_explicit_and_natural_shortcuts_resolve_directly(command, expected_keys):
    steps = desktop_steps(command, PIIEnclave(), foreground=77)
    assert [step.keys for step in steps] == expected_keys
    assert all(isinstance(step, ShortcutRequest) for step in steps)


def test_app_scoped_shortcuts_keep_app_and_launch_mode():
    open_paste = desktop_steps("open notepad and paste", PIIEnclave(), foreground=77)
    assert open_paste == [
        ShortcutRequest(keys="ctrl+v", label="Paste", app="notepad", launch=True)
    ]

    in_notepad_save = desktop_steps("ctrl+s in notepad", PIIEnclave(), foreground=77)
    assert in_notepad_save == [
        ShortcutRequest(keys="ctrl+s", label="Save", app="notepad", launch=False)
    ]

    switch_refresh = desktop_steps(
        "switch to chrome and refresh", PIIEnclave(), foreground=77
    )
    assert switch_refresh == [
        ShortcutRequest(keys="ctrl+r", label="Refresh", app="chrome", launch=False)
    ]


@pytest.mark.parametrize("combo", ["ctrl+alt+delete", "ctrl+alt+del", "win+l", "shift+delete"])
def test_dangerous_system_hotkeys_are_blocked(combo):
    with pytest.raises(RejectedCommand):
        normalize_hotkey(combo)


@pytest.mark.parametrize(
    "command",
    [
        "don't press ctrl+s",
        "do I save the file?",
        "how do I paste?",
    ],
)
def test_negated_or_question_shortcut_phrases_are_rejected(command):
    assert parse_shortcut(command, foreground=77) is None


def test_quoted_notepad_text_is_never_intercepted_as_shortcut():
    steps = desktop_steps('open notepad and type "ctrl+s and alt+f4"', PIIEnclave())
    assert [s.action for s in steps] == ["open", "type"]


def test_execute_shortcut_handles_global_clipboard_and_alt_f4(monkeypatch):
    enclave = PIIEnclave()
    desktop = windows_desktop.WindowsDesktop(Mock(), threading.Event(), enclave)
    desktop.input = Mock()
    desktop.dispatch = Mock()
    desktop.window_target = Mock(return_value="target")
    desktop.auto.GetForegroundWindow.return_value = 77
    desktop.auto.ControlFromHandle.return_value = Mock(NativeWindowHandle=77)
    desktop.identify = Mock(return_value="chrome")

    fake_user = SimpleNamespace(
        IsWindow=Mock(return_value=True),
        GetForegroundWindow=Mock(return_value=77),
        GetClipboardSequenceNumber=Mock(side_effect=[1, 2]),
    )
    monkeypatch.setattr(
        windows_desktop.ctypes,
        "windll",
        SimpleNamespace(user32=fake_user),
        raising=False,
    )

    assert (
        desktop.perform(ShortcutRequest(keys="win+d", label="Show desktop", is_global=True))
        == "Show desktop"
    )
    desktop.input.hotkey.assert_called_with("win", "d")

    assert (
        desktop.perform(ShortcutRequest(keys="ctrl+c", label="Copy", hwnd=77))
        == "Copy (CTRL+C)"
    )
    desktop.dispatch.assert_called_with("hotkey", "target", "ctrl+c")

    assert (
        desktop.perform(ShortcutRequest(keys="ctrl+s", label="Save", hwnd=77))
        == "Save (CTRL+S)"
    )
    desktop.dispatch.assert_called_with("hotkey", "target", "ctrl+s")

    fake_user.IsWindow = Mock(side_effect=[True, False])
    assert (
        desktop.perform(ShortcutRequest(keys="alt+f4", label="Close window", hwnd=77))
        == "Closed window (Alt+F4)"
    )
    assert desktop.hwnd == 0
