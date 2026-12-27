"""Save a verified new note and select only that file in an owned Windows dialog."""

from __future__ import annotations

import ctypes
from pathlib import Path
from uuid import uuid4

from taskdive.agents.app_launcher import _default_user_folder
from taskdive.agents.desktop_language import DesktopError


def _root_owner(hwnd):
    # GA_ROOTOWNER follows both child windows and owned modal dialogs.
    return ctypes.windll.user32.GetAncestor(hwnd, 3)


def choose_file(desktop, path: Path, *, save=False):
    """Use the standard Windows file dialog without global keystrokes or clipboard."""
    auto = desktop.auto
    owner = _root_owner(desktop.hwnd)
    title = "Save As" if save else "Open"
    error = f"Couldn’t verify the {title} dialog. Check the active window."

    def dialog():
        hwnd = auto.GetForegroundWindow()
        if not hwnd or hwnd == desktop.hwnd:
            return None
        window = auto.ControlFromHandle(hwnd)
        if not window or window.ClassName != "#32770":
            return None
        if not owner or _root_owner(hwnd) != owner or window.Name != title:
            raise DesktopError(error)
        return window

    window = desktop.wait(dialog, error, 8)

    def check():
        if (
            desktop.cancel.is_set()
            or auto.GetForegroundWindow() != window.NativeWindowHandle
        ):
            raise DesktopError(error)

    def controls():
        check()
        # The filename edit and default button have standard dialog control IDs.
        fields, buttons = [], []
        for node, _ in auto.WalkControl(window, includeTop=False, maxDepth=10):
            if (
                node.ControlTypeName not in {"EditControl", "ButtonControl"}
                or node.IsOffscreen
            ):
                continue
            if (
                node.ControlTypeName == "EditControl"
                and node.AutomationId in {"1148", "1001"}
                and node.Name.rstrip(":") == "File name"
            ):
                fields.append(node)
            if (
                node.ControlTypeName == "ButtonControl"
                and node.AutomationId == "1"
                and node.Name == ("Save" if save else "Open")
            ):
                buttons.append(node)
        if len(fields) == len(buttons) == 1:
            return fields[0].GetValuePattern(), buttons[0]
        return None

    value, button = desktop.wait(controls, error)
    check()
    value.SetValue(str(path))
    check()
    if value.Value != str(path) or not button.IsEnabled or (save and path.exists()):
        raise DesktopError(error)
    check()
    button.GetInvokePattern().Invoke()
    desktop.wait(
        lambda: auto.GetForegroundWindow() == desktop.hwnd,
        f"{title} did not finish. Check the dialog before retrying.",
        8,
    )
    desktop.check()


def matches_note(path: Path, text: str) -> bool:
    try:
        return (
            not path.is_symlink()
            and path.is_file()
            and path.stat().st_size <= 65536
            and path.read_text(encoding="utf-8-sig") == text
        )
    except (OSError, UnicodeError):
        return False


def save_note(desktop, text: str) -> Path:
    folders = _default_user_folder("documents")
    directory = (folders[0] if folders else Path.home() / "Documents") / "TaskDive"
    try:
        directory.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise DesktopError("Couldn’t create the TaskDive folder in Documents.") from exc
    path = directory / f"TaskDive-{uuid4().hex[:12]}.txt"
    editor = desktop.notepad_editor()
    current = editor.GetTextPattern().DocumentRange.GetText(65536)
    current = current.replace("\r\n", "\n").replace("\r", "\n")
    if (
        not text.strip()
        or current.rstrip("\n") != text.rstrip("\n")
        or not editor.HasKeyboardFocus
    ):
        raise DesktopError("Notepad changed. No file saved or sent.")
    desktop.dispatch("hotkey", desktop.window_target(), "ctrl+shift+s")
    choose_file(desktop, path, save=True)
    desktop.wait(
        lambda: matches_note(path, text),
        "Couldn’t verify the saved note in Documents/TaskDive. Nothing sent.",
    )
    return path
