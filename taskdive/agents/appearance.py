"""Choose the Windows color mode in Settings and check the resulting selection."""

from dataclasses import dataclass
import os
import re

from taskdive.agents.app_controls import (
    _check_root,
    _pointer_click,
    _refreshable,
    _scan,
    _window_matches,
)
from taskdive.agents.app_launcher import AppLaunchError, DesktopAppResolver
from taskdive.agents.desktop_language import DesktopError
from taskdive.agents.executor import _focus_win32_window


@dataclass(frozen=True)
class ColorMode:
    name: str


def color_mode_request(text):
    scope = r"(?:the )?(?:windows )?settings(?: app)?"
    change = (
        r"(?:(?:enable|turn on|switch to|use|activate|choose|select|set) (?:the )?"
        r"|(?:set|change|switch) (?:the )?(?:windows )?(?:color mode|theme|appearance|mode) to )"
        r"(dark|light)(?: mode| theme)?"
    )
    match = re.fullmatch(
        rf"(?:(?:open|launch|start|go to|in|use) )?{scope}(?:,? (?:and then|and|then|to) |,? ){change}",
        text,
        re.I,
    ) or re.fullmatch(rf"{change} (?:in|on) (?:{scope}|windows)", text, re.I)
    return ColorMode(match[1].title()) if match else None


def _open_colors(desktop):
    try:
        plan = DesktopAppResolver().resolve_launch_plan("Settings")
    except AppLaunchError as exc:
        raise DesktopError("Windows Settings is not available.") from exc
    if plan.kind != "aumid" or plan.executable.casefold() != (
        "windows.immersivecontrolpanel_cw5n1h2txyewy!microsoft.windows.immersivecontrolpanel"
    ):
        raise DesktopError("Couldn’t verify the Windows Settings app.")
    desktop.check()
    os.startfile("ms-settings:colors")

    @_refreshable
    def window():
        desktop.check()
        matches = [
            w
            for w in desktop.auto.GetRootControl().GetChildren()
            if w.NativeWindowHandle and _window_matches(desktop, w, "Settings", plan)
        ]
        return matches[0] if len(matches) == 1 else None

    root = desktop.wait(
        window, "Couldn’t verify one Windows Settings window.", 10, 0.15
    )
    desktop.check()
    if desktop.auto.GetForegroundWindow() != root.NativeWindowHandle:
        _focus_win32_window(root.NativeWindowHandle)
    desktop.hwnd = root.NativeWindowHandle
    desktop.check()
    return root


def set_color_mode(desktop, request):
    root = _open_colors(desktop)
    auto = desktop.auto

    def check():
        _check_root(desktop, root, None)

    @_refreshable
    def picker():
        check()
        matches = [
            c
            for c in _scan(root, exhaustive=True, nested=True, check=desktop.check)
            if c.ControlTypeName == "ComboBoxControl"
            and c.IsEnabled
            and c.AutomationId == "SystemSettings_Personalize_Color_ColorMode_ComboBox"
        ]
        return matches[0] if len(matches) == 1 else None

    def selected(combo):
        check()
        pattern = combo.GetPattern(auto.PatternId.SelectionPattern)
        if not pattern:
            raise DesktopError("Windows did not expose the current color mode.")
        items = pattern.GetSelection()
        return len(items) == 1 and items[0].Name == request.name

    combo = desktop.wait(
        picker, "Couldn’t find Choose your mode in Settings.", 10, 0.15
    )
    if selected(combo):
        return f"Windows is already in {request.name} mode."
    expand = combo.GetPattern(auto.PatternId.ExpandCollapsePattern)
    if not expand:
        raise DesktopError("Couldn’t open the Windows color mode list.")
    check()
    if expand.ExpandCollapseState == 0:
        expand.Expand()

    @_refreshable
    def option():
        check()
        matches = [
            c
            for c in combo.GetChildren()
            if c.ControlTypeName == "ListItemControl"
            and c.Name == request.name
            and c.IsEnabled
            and not c.IsOffscreen
        ]
        return matches[0] if len(matches) == 1 else None

    item = desktop.wait(option, "The requested Windows color mode was not available.")

    def guard():
        check()
        if (
            item.Name != request.name
            or combo.IsOffscreen
            or not combo.IsEnabled
            or expand.ExpandCollapseState != 1
            or not auto.ControlsAreSame(item.GetParentControl(), combo)
        ):
            raise DesktopError("Color mode list changed. Stopped.")

    # Selecting the UIA item alone may leave the WinUI flyout open. Commit
    # one user-equivalent click and re-read the new tree after Windows repaints.
    _pointer_click(desktop, item, guard)

    @_refreshable
    def confirmed():
        current = picker()
        if not current:
            return False
        state = current.GetPattern(auto.PatternId.ExpandCollapsePattern)
        return bool(state and state.ExpandCollapseState == 0 and selected(current))

    desktop.wait(
        confirmed,
        "Windows did not confirm the requested color mode. Check Settings.",
        12,
        0.2,
    )
    return f"Windows switched to {request.name} mode."
