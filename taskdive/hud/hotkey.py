"""Own exactly one Windows shortcut for the life of a Spotlight window."""

import ctypes
import sys
from ctypes import wintypes

WM_HOTKEY = 0x0312
HOTKEY_ID = 0x5444
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20
VK_ESCAPE = 0x1B


class SpotlightHotkey:
    def __init__(self, *, key=VK_SPACE, modifiers=MOD_CONTROL):
        self.hwnd = None
        self.key = key
        self.modifiers = modifiers
        self.identifier = HOTKEY_ID if key == VK_SPACE else HOTKEY_ID + 1

    def register(self, window):
        if self.hwnd is not None:
            return True
        if sys.platform != "win32":
            return False
        hwnd = wintypes.HWND(int(window.winId()))
        if ctypes.windll.user32.RegisterHotKey(
            hwnd, self.identifier, self.modifiers | MOD_NOREPEAT, self.key
        ):
            self.hwnd = hwnd
            return True
        return False

    def matches(self, address):
        if self.hwnd is None:
            return False
        msg = wintypes.MSG.from_address(int(address))
        return msg.message == WM_HOTKEY and msg.wParam == self.identifier

    def release(self):
        if self.hwnd is not None:
            ctypes.windll.user32.UnregisterHotKey(self.hwnd, self.identifier)
            self.hwnd = None
