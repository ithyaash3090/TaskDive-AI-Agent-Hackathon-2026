"""Follow the desktop's app appearance without changing any OS preferences."""

import sys

from PyQt5.QtGui import QPalette
from PyQt5.QtWidgets import QApplication

from .tokens import QSS_TOKENS

# Match the Workflows palette. Use deeper reds behind small white labels
# and reserve the full signal red for the mark, focus ring and motion.
CHARCOAL = "#1c1e22"
SILVER = "#d6dae1"
SIGNAL = "#f32c36"
PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"

LIGHT = {
    **QSS_TOKENS,
    "hud-fill": "#ffffff",
    "canvas": "#f2f3f5",
    "surface": "#fafafb",
    "inset": "#e6e8eb",
    "ink": CHARCOAL,
    "muted": "#555962",
    "line": SILVER,
    "control": "#777c85",
    "signal": SIGNAL,
    "accent": "#b51221",
    "primary": "#cf1323",
    "primary-hover": "#b80f1f",
    "tint": "#ffe6e7",
    "read": "#30363e",
    "read-bg": "#e3e7ec",
    "change": "#50545d",
    "change-bg": "#eaecef",
    "commit": "#a31221",
    "commit-bg": "#ffe6e7",
    "on-commit": "#ffffff",
    "danger": "#af0d1c",
    "danger-bg": "#ffe2e4",
    "r-hud": "14px",
}

DARK = {
    **LIGHT,
    "canvas": "#15161a",
    "surface": "#26282d",
    "hud-fill": CHARCOAL,
    "inset": "#303237",
    "ink": "#f6f7f9",
    "muted": "#c1c5cd",
    "line": "#484c54",
    "control": "#777c85",
    "accent": "#ff747b",
    "tint": "#421f24",
    "read": SILVER,
    "read-bg": "#363a41",
    "change": "#bfc4ce",
    "change-bg": "#34363b",
    "commit": "#ff747b",
    "commit-bg": "#421f24",
    "on-commit": CHARCOAL,
    "danger": "#ff9296",
    "danger-bg": "#4c2127",
}


def system_colors() -> dict[str, str]:
    if sys.platform == "win32":
        # Qt 5's default Windows palette can stay light even in dark app mode.
        try:
            import winreg

            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE) as key:
                light, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            if light in (0, 1):
                return LIGHT if light else DARK
        except (OSError, ImportError):
            pass
    background = QApplication.palette().color(QPalette.Window)
    return DARK if background.lightness() < 128 else LIGHT


def transparency_enabled():
    if sys.platform != "win32" or QApplication.platformName() != "windows":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE) as key:
            enabled, _ = winreg.QueryValueEx(key, "EnableTransparency")
        return bool(enabled)
    except OSError:
        return True


def glass_colors(colors):
    if colors is DARK:
        top, bottom, rim, edge, well, focus = (
            "35, 38, 48, 227",
            "18, 20, 26, 237",
            "208, 218, 242, 59",
            "225, 230, 248, 100",
            "11, 13, 20, 178",
            "#ff626b",
        )
    else:
        top, bottom, rim, edge, well, focus = (
            "255, 255, 255, 234",
            "236, 240, 248, 239",
            "53, 63, 85, 65",
            "255, 255, 255, 250",
            "255, 255, 255, 210",
            "#bc2436",
        )
    return {
        **colors,
        "r-hud": "18px",
        "glass-top": f"rgba({top})",
        "glass-bottom": f"rgba({bottom})",
        "glass-rim": f"rgba({rim})",
        "glass-edge": f"rgba({edge})",
        "glass-well": f"rgba({well})",
        "glass-focus": focus,
    }
