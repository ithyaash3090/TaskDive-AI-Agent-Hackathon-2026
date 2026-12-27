"""One verified inverse operation, held in memory only."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

from taskdive.agents.desktop_language import DesktopError
from taskdive.agents.executor import _focus_win32_window


_CHANGED = "The original window or document changed. Nothing was undone."


@dataclass(frozen=True, repr=False)
class NoteUndo:
    hwnd: int
    pid: int
    editor: int
    before: str
    after: str

    def restore(self, desktop):
        window = desktop.auto.ControlFromHandle(self.hwnd)
        if (
            not window
            or window.ProcessId != self.pid
            or desktop.identify(window) != "notepad"
        ):
            raise DesktopError(_CHANGED)
        desktop.check()
        _focus_win32_window(hwnd=self.hwnd)
        desktop.hwnd, desktop.app = self.hwnd, "notepad"
        editor = desktop.notepad_editor()
        if (
            not self.editor
            or editor.NativeWindowHandle != self.editor
            or not editor.HasKeyboardFocus
        ):
            raise DesktopError(_CHANGED)
        pattern = editor.GetTextPattern()

        def read():
            return pattern.DocumentRange.GetText(65536)

        if read() != self.after or len(self.after) >= 65536:
            raise DesktopError(_CHANGED)
        # Native editing keeps the restoration in the editor's undo stack.
        # Target only the verified control; no clipboard or global keystrokes.
        send = ctypes.windll.user32.SendMessageTimeoutW
        desktop.check()
        if not send(self.editor, 0x00B1, 0, -1, 2, 500, None):  # EM_SETSEL
            raise DesktopError("Couldn’t select the original edit.")
        desktop.check()
        if read() != self.after or not editor.HasKeyboardFocus:
            raise DesktopError(_CHANGED)
        if not send(
            self.editor, 0x00C2, 1, ctypes.c_wchar_p(self.before), 2, 500, None
        ):
            raise DesktopError("Check Notepad before retrying undo.")
        desktop.wait(
            lambda: read() == self.before, "Couldn’t verify the restored text."
        )
        return "Restored the previous Notepad text"


class Placement(ctypes.Structure):
    _fields_ = [
        ("length", wintypes.UINT),
        ("flags", wintypes.UINT),
        ("showCmd", wintypes.UINT),
        ("min", wintypes.POINT),
        ("max", wintypes.POINT),
        ("normal", wintypes.RECT),
    ]


def placement(hwnd):
    value = Placement()
    value.length = ctypes.sizeof(value)
    if ctypes.windll.user32.GetWindowPlacement(hwnd, ctypes.byref(value)):
        return bytes(value)
    return None


@dataclass(frozen=True, repr=False)
class WindowUndo:
    hwnd: int
    pid: int
    before: bytes
    after: bytes

    def restore(self, desktop):
        window = desktop.auto.ControlFromHandle(self.hwnd)
        if (
            not window
            or window.ProcessId != self.pid
            or placement(self.hwnd) != self.after
        ):
            raise DesktopError(_CHANGED)
        previous = Placement.from_buffer_copy(self.before)
        desktop.check()
        if not ctypes.windll.user32.SetWindowPlacement(
            self.hwnd, ctypes.byref(previous)
        ):
            raise DesktopError("Couldn’t restore the window.")
        desktop.wait(
            lambda: placement(self.hwnd) == self.before,
            "Check the restored window position.",
        )
        return "Restored the previous window position"
