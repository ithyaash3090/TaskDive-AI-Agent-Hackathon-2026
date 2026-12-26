"""Draw with Paint's native shape tools on a verified, clear part of the canvas."""

from __future__ import annotations

import ctypes
from dataclasses import dataclass
import re

import cv2
import numpy as np

from taskdive.agents.desktop_language import (
    DesktopError,
    ENDING,
    POLITE,
    RejectedCommand,
)
from taskdive.schemas import BoundingBox

_TOOLS = {
    "circle": "Oval",
    "ellipse": "Oval",
    "oval": "Oval",
    "square": "Rectangle",
    "rectangle": "Rectangle",
    "triangle": "Triangle",
    "line": "Line",
}
_APP = r"(?:(?:the|my) )?(?:(?:ms|microsoft|windows) ?)?paint(?: app)?"
_DRAW = r"(?:draw|make|create|sketch|paint) (?:an? |one )?(" + "|".join(_TOOLS) + ")"


@dataclass(frozen=True)
class Drawing:
    shape: str


def parse_drawing(command: str) -> Drawing | None:
    text = ENDING.sub("", POLITE.sub("", command.strip().strip(".!?"))).lower()
    match = re.fullmatch(
        rf"(?:(?:open|launch|start|use|in|on|using) )?{_APP}[, ]+(?:(?:and then|and|then|to) )?{_DRAW}",
        text,
    ) or re.fullmatch(rf"{_DRAW} (?:in|on|using|with) {_APP}", text)
    if match:
        if re.match(r"^(?:can|could|should) i\b", command.strip(), re.I):
            raise RejectedCommand("Use a direct drawing command.")
        return Drawing(match[1])
    return None


def _placement(image, shape):
    """Find room without drawing over existing work, scroll bars or canvas handles."""
    height, width = image.shape[:2]
    side = min(width // 2, height // 2, 320)
    if side < 96:
        raise DesktopError("Enlarge the visible Paint canvas first.")
    w = side
    h = int(side * 0.62) if shape in {"oval", "ellipse", "rectangle"} else side
    if shape == "line":
        h = 0
    # A solid white patch is also a useful distinction between paper and workspace.
    for cy in (height // 2, height // 3, 2 * height // 3):
        for cx in (width // 2, width // 4, 3 * width // 4):
            x, y = cx - w // 2, cy - h // 2
            if x < 16 or y < 16 or x + w + 16 >= width or y + h + 16 >= height:
                continue
            patch = image[y - 16 : y + h + 17, x - 16 : x + w + 17]
            if np.all(patch >= 250):
                return x, y, w, h
    raise DesktopError("Make a blank white area visible in Paint first.")


def _verified(image, shape, box):
    """Measure coverage of the requested outline, ignoring changes elsewhere."""
    x, y, w, h = box
    contour = np.zeros(image.shape[:2], np.uint8)
    if shape in {"circle", "oval", "ellipse"}:
        cv2.ellipse(contour, (x + w // 2, y + h // 2), (w // 2, h // 2), 0, 0, 360, 1)
    elif shape == "triangle":
        points = np.array([(x + w // 2, y), (x, y + h), (x + w, y + h)], np.int32)
        cv2.polylines(contour, [points], True, 1)
    elif shape == "line":
        cv2.line(contour, (x, y), (x + w, y), 1)
    else:
        cv2.rectangle(contour, (x, y), (x + w, y + h), 1)
    ink = (image.min(axis=2) < 215).astype(np.uint8)
    edges = cv2.morphologyEx(ink, cv2.MORPH_GRADIENT, np.ones((3, 3), np.uint8))
    nearby = cv2.dilate(edges, np.ones((11, 11), np.uint8))
    return nearby[contour != 0].mean() >= 0.88


def _drag(start, end, check):
    """Release the button even on cancellation or a foreground change."""
    user = ctypes.windll.user32
    check()
    if user.GetAsyncKeyState(1) & 0x8000 or not user.SetCursorPos(*start):
        raise DesktopError("Release the mouse before drawing.")
    check()
    user.mouse_event(0x0002, 0, 0, 0, 0)
    try:
        for i in range(1, 13):
            check()
            x, y = (a + (b - a) * i // 12 for a, b in zip(start, end))
            if not user.SetCursorPos(x, y):
                raise DesktopError("Drawing interrupted.")
    finally:
        user.mouse_event(0x0004, 0, 0, 0, 0)


def draw(desktop, drawing):
    desktop.open_app("paint")
    desktop.check()
    auto = desktop.auto
    if auto.IsIconic(desktop.hwnd):
        auto.ShowWindow(desktop.hwnd, 9)
        desktop.wait(lambda: not auto.IsIconic(desktop.hwnd), "Restore Paint first.")
    window = auto.ControlFromHandle(desktop.hwnd)
    shape = drawing.shape
    tool = _TOOLS[shape]
    button = window.ButtonControl(AutomationId=tool + "Tool")
    view = window.PaneControl(ClassName="MSPaintView")
    if (
        not view.Exists(2)
        or not button.Exists(2)
        or button.IsOffscreen
        or not button.IsEnabled
    ):
        raise DesktopError("Expand Paint’s Shapes toolbar and canvas.")
    toggle = button.GetTogglePattern()
    if not toggle:
        raise DesktopError("Can’t verify Paint’s shape tool.")
    desktop.check()
    if toggle.ToggleState != 1:
        toggle.Toggle()
    desktop.wait(lambda: toggle.ToggleState == 1, "Paint didn’t select the shape.")
    rect = view.BoundingRectangle
    if min(rect.top, rect.left) < 0 or min(rect.width(), rect.height()) < 192:
        raise DesktopError("Make the Paint canvas fully visible on the main screen.")
    bounds = BoundingBox(
        x=rect.left, y=rect.top, width=rect.width(), height=rect.height()
    )

    def capture():
        desktop.check()
        if view.BoundingRectangle != rect:
            raise DesktopError("Paint moved during drawing.")
        return desktop.capture.capture_region(bounds).image_bgr

    box = _placement(capture(), shape)
    x, y, w, h = box
    start = rect.left + x, rect.top + y
    end = start[0] + w, start[1] + h

    def check_canvas():
        desktop.check()
        if toggle.ToggleState != 1 or view.BoundingRectangle != rect:
            raise DesktopError("Paint tool or canvas changed.")
        for px, py in (start, end, (start[0] + w // 2, start[1] + h // 2)):
            control = auto.ControlFromPoint(px, py)
            if (
                not control
                or control.GetTopLevelControl().NativeWindowHandle != desktop.hwnd
                or not auto.ControlsAreSame(control.GetParentControl(), view)
            ):
                raise DesktopError("The Paint canvas is covered.")

    check_canvas()
    _drag(start, end, desktop.check)
    check_canvas()
    auto.SendKeys("{Enter}", waitTime=0.05)
    desktop.wait(
        lambda: _verified(capture(), shape, box),
        "Couldn’t verify the outline. Check Paint before retrying.",
        2,
    )
    return f"Drew a{'n' if shape[0] in 'aeiou' else ''} {shape} in Paint"
