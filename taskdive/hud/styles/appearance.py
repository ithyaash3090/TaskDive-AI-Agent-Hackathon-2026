"""Follow the desktop's app appearance without changing any OS preferences."""

import sys

from PyQt5.QtGui import QPalette
from PyQt5.QtWidgets import QApplication

from .tokens import QSS_TOKENS

LIGHT = {
    **QSS_TOKENS,
    "hud-fill": "#ffffff",
    "accent": "#6041dc",
    "primary": "#6546e5",
    "primary-hover": "#5436cd",
    "on-commit": "#ffffff",
}

DARK = {
    **LIGHT,
    "canvas": "#14151b",
    "surface": "#101116",
    "hud-fill": "#1b1c23",
    "inset": "#2b2c36",
    "ink": "#f5f5fb",
    "muted": "#b2b4c4",
    "line": "#3d3f4d",
    "control": "#696c80",
    "accent": "#b3a2ff",
    "tint": "#342b56",
    "read": "#76e2ba",
    "read-bg": "#173a31",
    "change": "#afcaff",
    "change-bg": "#213453",
    "commit": "#ffca84",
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
