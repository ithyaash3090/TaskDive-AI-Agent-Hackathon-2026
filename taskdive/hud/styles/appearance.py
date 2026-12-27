"""Follow the desktop's app appearance without changing any OS preferences."""

import sys

from PyQt5.QtGui import QPalette
from PyQt5.QtWidgets import QApplication

from .tokens import QSS_TOKENS

LIGHT = {
    **QSS_TOKENS,
    "hud-fill": "#ffffff",
    "canvas": "#f5f6f8",
    "surface": "#f8f9fb",
    "inset": "#eef0f3",
    "line": "#d9dce3",
    "control": "#8a90a0",
    "accent": "#5344c4",
    "primary": "#5344c4",
    "primary-hover": "#4738ad",
    "on-commit": "#ffffff",
    "on-primary": "#ffffff",
    "r-hud": "12px",
}

DARK = {
    **LIGHT,
    "canvas": "#101014",
    "surface": "#18181f",
    "hud-fill": "#18181f",
    "inset": "#22222a",
    "ink": "#edecf3",
    "muted": "#b7b6c4",
    "line": "#32323d",
    "control": "#707086",
    "accent": "#b5a4ff",
    "primary": "#b5a4ff",
    "on-primary": "#171325",
    "primary-hover": "#c6b6ff",
    "tint": "#302842",
    "read": "#76e2ba",
    "read-bg": "#173a31",
    "change": "#afcaff",
    "change-bg": "#213453",
    "commit": "#f4c27a",
    "commit-bg": "#45321f",
    "on-commit": "#241506",
    "danger": "#ffa0ac",
    "danger-bg": "#482630",
}


def system_colors() -> dict[str, str]:
    if sys.platform == "win32":
        # Qt 5's default Windows palette can stay light even in dark app mode.
        try:
            import winreg

            path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
                light, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            if light in (0, 1):
                return LIGHT if light else DARK
        except (OSError, ImportError):
            pass
    background = QApplication.palette().color(QPalette.Window)
    return DARK if background.lightness() < 128 else LIGHT
