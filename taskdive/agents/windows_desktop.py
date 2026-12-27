"""Local Windows app discovery, visual grounding and verified desktop operations."""

from __future__ import annotations

import ctypes
import os
import re
import threading
import time
from collections.abc import Callable
from decimal import Decimal, InvalidOperation
from pathlib import Path

import cv2
import numpy as np

from taskdive.agents.app_controls import (
    ControlRequest, _check_root, _input_stamp, background_action, bind_controls, control_action, control_sequence,
)
from taskdive.agents.app_launcher import (
    AppLaunchError,
    DesktopAppResolver,
    close_desktop_app,
    execute_launch_resolution,
)
from taskdive.agents.camera import CameraPhoto, take_photo
from taskdive.agents.appearance import ColorMode, set_color_mode
from taskdive.agents.desktop_language import evaluate_arithmetic
from taskdive.agents.documents import Document, create_document
from taskdive.agents.timers import Timer, start_timer
from taskdive.agents.desktop_plan import MENUS, Action, DesktopError
from taskdive.agents.executor import OSKinematicsExecutor, PyAutoGUIBackend, _focus_win32_window
from taskdive.agents.gmail import GmailMessage, GmailSender
from taskdive.agents.in_app import (
    BackgroundRequest,
    ClearNotepadRequest,
    ControlSequence,
    NewNote,
    NotepadWriteRequest,
    SaveNote,
    SendNote,
    ViewCommand,
    _VIEW,
)
from taskdive.agents.media_controls import MediaPlayer, MediaRequest
from taskdive.agents.note_files import check_note, open_note, save_note
from taskdive.agents.paint import Drawing, draw
from taskdive.agents.shortcuts import ShortcutRequest
from taskdive.agents.task_undo import NoteUndo, WindowUndo, placement
from taskdive.agents.whatsapp import WhatsAppMessage, WhatsAppSender
from taskdive.agents.whatsapp_actions import WhatsAppAction, WhatsAppController
from taskdive.config import VLMConfig
from taskdive.enclave import PIIEnclave, ScreenCapturer
from taskdive.graph.uia_tree import UIATreeBuilder, get_window_geometry
from taskdive.graph.vlm_client import LlamaServerClient, VLMClientError
from taskdive.schemas import (
    BoundingBox,
    GroundSource,
    PlannedStep,
    RiskTier,
    UIElementNode,
)

# Only the controller chooses the executable, key sequence and screen position.
PROGRAMS = {
    "notepad": ("notepad.exe",),
    "calculator": ("calculatorapp.exe", "calculator.exe", "calc.exe"),
    "paint": ("mspaint.exe",),
    "explorer": ("explorer.exe",),
    "edge": ("msedge.exe",),
    "chrome": ("chrome.exe",),
    "brave": ("brave.exe",),
    "firefox": ("firefox.exe",),
    "code": ("code.exe",),
    "word": ("winword.exe",),
    "excel": ("excel.exe",),
    "powerpoint": ("powerpnt.exe",),
}
SHORTCUTS = {
    "select_all": "ctrl+a",
    "copy": "ctrl+c",
    "undo": "ctrl+z",
    "redo": "ctrl+y",
    "new_tab": "ctrl+t",
    "next_tab": "ctrl+tab",
    "previous_tab": "ctrl+shift+tab",
}
BROWSERS = {"chrome", "firefox", "edge", "brave"}
WINDOW_ACTIONS = {"minimize": 6, "maximize": 3, "restore": 9}
try:
    import _ctypes

    _COM_ERRORS = (OSError, getattr(_ctypes, "COMError", OSError))
except ImportError:
    _COM_ERRORS = (OSError,)


def installed_program(app: str) -> Path:
    import winreg

    windows = Path(os.environ["SYSTEMROOT"])
    system = windows / "System32"
    fixed = {
        "notepad": system / "notepad.exe",
        "calculator": system / "calc.exe",
        "explorer": windows / "explorer.exe",
        "paint": system / "mspaint.exe",
    }
    if app in fixed and fixed[app].is_file():
        return fixed[app]
    if app == "paint":
        alias = Path(os.environ["LOCALAPPDATA"]) / "Microsoft/WindowsApps/mspaint.exe"
        if alias.is_file():
            return alias
    if app == "code":
        for base in (
            Path(os.environ["LOCALAPPDATA"]) / "Programs",
            Path(os.environ["PROGRAMFILES"]),
        ):
            code = base / "Microsoft VS Code/Code.exe"
            if code.is_file():
                return code
    if app not in PROGRAMS:
        raise DesktopError(f"Couldn’t locate {app.title()} on this PC.")
    exe = PROGRAMS[app][0]
    key = rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{exe}"
    for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(hive, key) as entry:
                path = Path(
                    os.path.expandvars(winreg.QueryValueEx(entry, "")[0].strip('"'))
                )
            if (
                path.is_absolute()
                and not path.drive.startswith("\\")
                and path.is_file()
                and path.name.lower() == exe
            ):
                return path
        except OSError:
            continue
    raise DesktopError(f"Couldn’t locate {app.title()} on this PC.")


def visible_shape(bgr: np.ndarray) -> bool:
    """Reject blank or hidden controls before any pointer dispatch."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(gray, 28, 85)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    return any(max(cv2.boundingRect(contour)[2:]) >= 4 for contour in contours)


def changed(before: np.ndarray, after: np.ndarray) -> bool:
    if before.shape != after.shape:
        return True
    delta = cv2.absdiff(before, after)
    gray = cv2.cvtColor(delta, cv2.COLOR_BGR2GRAY)
    return np.count_nonzero(gray > 24) > 12


def menu_target(nodes: list[UIElementNode], label: str) -> UIElementNode:
    """WinUI may expose both a menu item and its button at identical bounds."""
    matches = [
        node
        for node in nodes
        if node.name.lower() == label.lower()
        and node.control_type in {"MenuItemControl", "ButtonControl", "TabItemControl"}
        and node.properties.get("is_enabled", True)
    ]
    if not matches or any(node.bounds != matches[0].bounds for node in matches):
        raise DesktopError("Couldn’t find one matching menu.")
    return matches[0]


def locate_control(reference: np.ndarray, region: np.ndarray) -> tuple[int, int] | None:
    """Locate the control's visual center again in a wider live crop."""
    height, width = reference.shape[:2]
    if (
        height > region.shape[0]
        or width > region.shape[1]
        or not visible_shape(reference)
    ):
        return None
    scores = cv2.matchTemplate(
        cv2.cvtColor(region, cv2.COLOR_BGR2GRAY),
        cv2.cvtColor(reference, cv2.COLOR_BGR2GRAY),
        cv2.TM_CCOEFF_NORMED,
    )
    _, score, _, (x, y) = cv2.minMaxLoc(scores)
    if score < 0.84:
        return None
    return x + width // 2, y + height // 2


def matches_result(expression: str, display: str) -> bool:
    """Cross-check the visible result of a validated arithmetic expression."""
    try:
        expected = evaluate_arithmetic(expression)
        shown = Decimal(display.replace("−", "-").replace(",", ""))
    except (ValueError, InvalidOperation, ZeroDivisionError):
        return False
    tolerance = max(abs(expected) * Decimal("1e-12"), Decimal("1e-12"))
    return shown.is_finite() and abs(shown - expected) <= tolerance


def _calculator_button_ids(expression: str) -> list[str]:
    """Map a BODMAS expression to Windows Calculator UIA button AutomationIds."""
    keys = {
        "+": "plusButton",
        "-": "minusButton",
        "*": "multiplyButton",
        "/": "divideButton",
        ".": "decimalSeparatorButton",
        "(": "openParenthesisButton",
        ")": "closeParenthesisButton",
    }
    ids: list[str] = []
    wrap_negate_depths: list[int] = []
    paren_depth = 0
    prev: str | None = None
    index = 0
    length = len(expression)
    while index < length:
        char = expression[index]
        if char in "+-" and prev in (None, "op", "("):
            if char == "-":
                if index + 1 < length and expression[index + 1].isdigit():
                    index += 1
                    while index < length and (
                        expression[index].isdigit() or expression[index] == "."
                    ):
                        c = expression[index]
                        ids.append(keys.get(c, f"num{c}Button"))
                        index += 1
                    ids.append("negateButton")
                    prev = "num"
                    continue
                if index + 1 < length and expression[index + 1] == "(":
                    ids.extend(["openParenthesisButton", "num0Button", "minusButton"])
                    wrap_negate_depths.append(paren_depth)
                    prev = "op"
                    index += 1
                    continue
            index += 1
            continue
        if char == "(":
            paren_depth += 1
            ids.append(keys[char])
            prev = "("
        elif char == ")":
            paren_depth -= 1
            ids.append(keys[char])
            while wrap_negate_depths and wrap_negate_depths[-1] == paren_depth:
                ids.append("closeParenthesisButton")
                wrap_negate_depths.pop()
            prev = ")"
        elif char in "+-*/":
            ids.append(keys[char])
            prev = "op"
        elif char == "." or char.isdigit():
            ids.append(keys.get(char, f"num{char}Button"))
            prev = "num"
        index += 1
    ids.append("equalButton")
    return ids


def _requires_scientific_calculator(expression: str) -> bool:
    """BODMAS parentheses and mixed precedence need Scientific mode on Windows."""
    if "(" in expression or ")" in expression:
        return True
    has_add_sub = bool(re.search(r"(?<=[0-9)])[+-]", expression))
    has_mul_div = "*" in expression or "/" in expression
    return has_add_sub and has_mul_div


class GuardedInput(PyAutoGUIBackend):
    """Recheck the foreground and cancellation at the actual input boundary."""

    def __init__(self, check: Callable[[], None]):
        super().__init__()
        self.check = check
        self.verify_point = None

    def move_to(self, x, y, duration=0.12):
        self.check()
        super().move_to(x, y, duration)

    def click(self, x, y, button="left", clicks=1):
        self.check()
        if self.verify_point:
            self.verify_point(x, y)
        self.check()
        super().click(x, y, button, clicks)

    def hotkey(self, *keys):
        self.check()
        super().hotkey(*keys)

    def scroll(self, clicks, x=None, y=None):
        self.check()
        super().scroll(clicks, x, y)


class AppInput(GuardedInput):
    """Constrain a vision continuation to the selected app or site."""

    def __init__(self, desktop, app, *, binding=None, hwnd=None):
        self.desktop = desktop
        self.root, self.origin = binding or bind_controls(
            desktop, ControlRequest(app, "inspect", hwnd=hwnd)
        )
        super().__init__(lambda: _check_root(desktop, self.root, self.origin))
        self.verify_point = self._inside

    def frame(self):
        """Exclude browser chrome and neighboring windows from site observations."""
        self.check()
        if not self.origin:
            return self.desktop.frame()
        window = self.desktop.window_target().bounds
        rect = self.root.BoundingRectangle
        x, y = max(window.x, rect.left), max(window.y, rect.top)
        width = min(window.right, rect.right) - x
        height = min(window.bottom, rect.bottom) - y
        if min(width, height) <= 0:
            raise DesktopError("The requested page is no longer visible.")
        bounds = BoundingBox(x=x, y=y, width=width, height=height)
        image = self.desktop.capture.capture_region(bounds).image_bgr
        self.check()
        return image

    def focus_window(self, hwnd=None, window_title=""):
        self.check()
        return True

    def _inside(self, x, y):
        self.check()
        auto = self.desktop.auto
        node = auto.ControlFromPoint(x, y)
        for _ in range(40):
            if not node:
                break
            if auto.ControlsAreSame(node, self.root):
                return
            if self.origin and node.ControlTypeName == "DocumentControl":
                break
            node = node.GetParentControl()
        raise DesktopError("The target is outside the requested application.")

    def scroll(self, clicks, x=None, y=None):
        self._inside(x, y)
        super().scroll(clicks, x, y)


class WindowsDesktop:
    def __init__(self, auto, cancel: threading.Event, enclave: PIIEnclave):
        self.auto = auto
        self.cancel = cancel
        self.enclave = enclave
        self.capture = ScreenCapturer()
        self.tree = UIATreeBuilder(max_depth=13, max_nodes=300)
        self.hwnd = 0
        self.app = ""
        self.fresh_document = False
        self._note_token: str | None = None
        self._new_note: Path | None = None
        self._saved_note: Path | None = None
        self.undo_record = None
        self.input = GuardedInput(self.check)
        self.executor = OSKinematicsExecutor(
            vault=enclave.vault, backend=self.input, move_duration_s=0.01
        )

    def check(self):
        if self.cancel.is_set():
            raise DesktopError("Stopped.")
        if not self.hwnd:
            return
        hwnd = self.auto.GetForegroundWindow()
        if hwnd == self.hwnd:
            return
        if (
            self.app == "notepad"
            and hwnd
            and self.auto.GetAncestor(hwnd, self.auto.GAFlag.Root) == self.hwnd
            and self.auto.ControlFromHandle(hwnd).ClassName == "RichEditD2DPT"
        ):
            return
        raise DesktopError("Focus changed. Switch back to the intended app and retry.")

    def wait(self, condition, message, timeout=4, interval=0.03):
        deadline = time.monotonic() + timeout
        while not self.cancel.is_set():
            result = condition()
            if result:
                return result
            if time.monotonic() >= deadline:
                if isinstance(message, DesktopError):
                    raise message
                raise DesktopError(message)
            self.cancel.wait(interval)
        raise DesktopError("Stopped.")

    def restore_background_focus(self, original, target, stamp):
        self.check()
        if (
            not ctypes.windll.user32.IsIconic(original)
            and self.auto.GetForegroundWindow() == target
            and _input_stamp() == stamp
        ):
            _focus_win32_window(original)

    def identify(self, window):
        if window is None:
            return ""
        pid = window.ProcessId
        name = next(
            (p.exeName.lower() for p in self.auto.GetProcesses(False) if p.pid == pid),
            "",
        )
        if name == "explorer.exe" and window.ClassName not in {
            "CabinetWClass",
            "ExploreWClass",
        }:
            return ""
        if name == "applicationframehost.exe" and window.Name == "Calculator":
            return "calculator"
        return next((app for app, names in PROGRAMS.items() if name in names), "")

    def frame(self):
        self.check()
        geometry = get_window_geometry(self.hwnd)
        if not geometry:
            raise DesktopError("The target window disappeared.")
        return self.capture.capture_region(geometry.bounds).image_bgr

    def wait_for_change(self, before, message):
        # Ignore single-frame redraws, cursor flashes and transient hover effects.
        previous = None

        def confirmed():
            nonlocal previous
            current = self.frame()
            if not changed(before, current):
                previous = None
                return False
            if previous is not None and previous.shape == current.shape:
                if before.shape != current.shape:
                    return True
                a = cv2.cvtColor(cv2.absdiff(before, previous), cv2.COLOR_BGR2GRAY)
                b = cv2.cvtColor(cv2.absdiff(before, current), cv2.COLOR_BGR2GRAY)
                if np.count_nonzero((a > 24) & (b > 24)) > 48:
                    return True
            previous = current
            return False

        self.wait(confirmed, message)

    def dispatch(self, action: str, target: UIElementNode, payload=None):
        self.check()
        step = PlannedStep(
            intent=action,
            action_type=action,
            target=target,
            sanitized_payload=payload,
            risk_tier=RiskTier.REVERSIBLE_UI,
        )
        outcome = self.executor.execute_step(step)
        if not outcome.executed:
            raise DesktopError("The action was blocked by the desktop policy.")

    def window_target(self):
        geometry = get_window_geometry(self.hwnd)
        if not geometry:
            raise DesktopError("Window unavailable.")
        return UIElementNode(
            element_id=str(self.hwnd),
            name=self.app,
            bounds=geometry.bounds,
            source=GroundSource.UIA_FAST_PATH,
        )

    def click(self, target: UIElementNode, *, fast: bool = False):
        """Use a fresh crop (or verified UIA center), reject covered buttons, then click."""
        self.check()
        box = target.bounds

        def verify_point(x, y):
            found = self.auto.ControlFromPoint(x, y)
            if not found or not found.IsEnabled:
                raise DesktopError("The target is unavailable.")
            automation_id = target.properties.get("automation_id")
            if found.Name.strip() != target.name or (
                automation_id and found.AutomationId != automation_id
            ):
                raise DesktopError("The target moved or is covered.")
            top = found.GetTopLevelControl()
            if not top or not self.hwnd or top.NativeWindowHandle != self.hwnd:
                raise DesktopError("Another window covers the target.")

        if fast:
            x, y = box.center
        else:
            image = self.capture.capture_region(box).image_bgr
            search = BoundingBox(
                x=max(0, box.x - 14),
                y=max(0, box.y - 14),
                width=box.width + 28,
                height=box.height + 28,
            )
            center = locate_control(image, self.capture.capture_region(search).image_bgr)
            if center is None:
                raise DesktopError("Couldn’t see the requested control.")
            x, y = search.x + center[0], search.y + center[1]

        verify_point(x, y)
        point = target.model_copy(
            update={"bounds": BoundingBox(x=x, y=y, width=1, height=1)}
        )
        self.input.verify_point = verify_point
        try:
            self.dispatch("click", point)
        finally:
            self.input.verify_point = None

    def open_app(self, app, *, switch=False):
        self.hwnd = 0
        self.check()
        if app not in PROGRAMS:
            return self._open_catalog_app(app)

        def foreground():
            control = self.auto.GetForegroundControl()
            if app == "notepad" and control and control.ClassName == "RichEditD2DPT":
                return control.GetTopLevelControl()
            return control

        current = foreground()
        if self.identify(current) == app:
            self.hwnd = current.NativeWindowHandle
            if self.auto.IsIconic(self.hwnd):
                self.auto.ShowWindow(self.hwnd, 9)
        else:
            existing = self._existing_windows(app)
            self.check()
            if existing:
                _focus_win32_window(hwnd=existing[0])
            elif switch:
                raise DesktopError(f"Open {app.title()} first.")
            else:
                path = installed_program(app)
                self.check()
                os.startfile(str(path))

            def activated():
                window = foreground()
                if self.identify(window) == app and (
                    not existing or window.NativeWindowHandle == existing[0]
                ):
                    return window.NativeWindowHandle
                return None

            self.hwnd = self.wait(
                activated, f"Couldn’t verify {app.title()} in front.", 10
            )
        self.app = app
        self.fresh_document = app == "notepad" and not switch
        self.wait(
            lambda: visible_shape(self.frame()),
            "The app opened but its window is blank.",
        )
        return f"{app.title()} is open"

    def _open_catalog_app(self, app: str) -> str:
        try:
            resolution = DesktopAppResolver().resolve_launch_plan(app)
            before_hwnd = self.auto.GetForegroundWindow()
            self.check()
            execute_launch_resolution(resolution)
        except AppLaunchError as exc:
            raise DesktopError(str(exc)) from exc

        def activated():
            window = self.auto.GetForegroundControl()
            if window is None or not window.NativeWindowHandle:
                return None
            if window.NativeWindowHandle != before_hwnd:
                return window.NativeWindowHandle
            if resolution.kind in {"browser_url", "file", "folder"} and self.identify(
                window
            ) in BROWSERS | {"explorer"}:
                return window.NativeWindowHandle
            return None

        self.hwnd = self.wait(
            activated, f"Couldn’t verify {resolution.display_name} in front.", 10
        )
        detected = self.identify(self.auto.ControlFromHandle(self.hwnd))
        self.app = detected or app
        self.fresh_document = False
        self.wait(
            lambda: visible_shape(self.frame()),
            "The app opened but its window is blank.",
        )
        if resolution.kind == "browser_url" and resolution.browser_name:
            return f"{resolution.display_name} opened in {resolution.browser_name}"
        if resolution.kind in {"file", "folder"}:
            return f"Opened {resolution.display_name}"
        return f"{resolution.display_name} is open"

    def _existing_windows(self, app):
        names = PROGRAMS[app]
        visible_matches = []
        minimized_matches = []
        pids = {
            p.pid for p in self.auto.GetProcesses(False) if p.exeName.lower() in names
        }
        for control in self.auto.GetRootControl().GetChildren():
            candidate = control.ProcessId in pids or (
                app == "calculator" and control.Name == "Calculator"
            )
            if candidate and self.identify(control) == app:
                hwnd = control.NativeWindowHandle
                if hwnd:
                    if self.auto.IsIconic(hwnd):
                        minimized_matches.append(hwnd)
                    else:
                        visible_matches.append(hwnd)
        return visible_matches + minimized_matches

    def notepad_editor(self):
        self.check()
        if self.app != "notepad":
            raise DesktopError("Open Notepad before editing text.")

        def resolve_editor():
            self.check()
            try:
                editor = self.auto.GetFocusedControl()
                # After Ctrl+N, WinUI may still report focus on the hidden old tab.
                if (
                    editor
                    and editor.ClassName == "RichEditD2DPT"
                    and not self.auto.IsWindowVisible(editor.NativeWindowHandle)
                ):
                    editor = None
                # WinUI sometimes starts with None focus or focus on a menu/tab.
                # Focus the unique, visible document in this exact Notepad window.
                if not editor or editor.ControlTypeName not in {
                    "DocumentControl",
                    "EditControl",
                }:
                    root = self.auto.ControlFromHandle(self.hwnd)
                    if not root:
                        return None
                    if root.ClassName != "Notepad":
                        raise DesktopError("Close the Notepad dialog before editing.")
                    documents = [
                        control
                        for control, _ in self.auto.WalkControl(
                            root, includeTop=False, maxDepth=4
                        )
                        if control.ControlTypeName in {"DocumentControl", "EditControl"}
                        and control.ClassName.lower()
                        in {"richeditd2dpt", "edit", "richedit50w"}
                        and control.IsEnabled
                        and not control.IsOffscreen
                        and control.GetTopLevelControl().NativeWindowHandle == self.hwnd
                    ]
                    if len(documents) == 1:
                        self.check()
                        documents[0].SetFocus()
                        self.wait(
                            lambda: documents[0].HasKeyboardFocus,
                            "Couldn’t focus the Notepad document.",
                            1,
                        )
                        self.check()
                        editor = self.auto.GetFocusedControl()
                if not editor or editor.ControlTypeName not in {
                    "DocumentControl",
                    "EditControl",
                }:
                    return None
                if editor.ClassName.lower() not in {
                    "richeditd2dpt",
                    "edit",
                    "richedit50w",
                }:
                    raise DesktopError("Couldn’t verify the Notepad editor.")
                if editor.GetTopLevelControl().NativeWindowHandle != self.hwnd:
                    return None
                if (
                    editor.ClassName == "RichEditD2DPT"
                    and not self.auto.IsWindowVisible(editor.NativeWindowHandle)
                ):
                    return None
                return editor
            except _COM_ERRORS:
                return None

        return self.wait(
            resolve_editor, "Place the cursor in the Notepad document first.", 3
        )

    def type_text(self, value):
        self._note_token = self._saved_note = None
        editor = self.notepad_editor()
        pattern = editor.GetTextPattern()
        if self._new_note:
            check_note(self, self._new_note)
            if pattern.DocumentRange.GetText(10).strip("\r\n"):
                raise DesktopError("The new Notepad document is no longer blank.")
        elif self.fresh_document and pattern.DocumentRange.GetText(10).strip("\r\n"):
            self.dispatch("hotkey", self.window_target(), "ctrl+n")

            def empty_editor():
                current = self.notepad_editor()
                if not current.GetTextPattern().DocumentRange.GetText(10).strip("\r\n"):
                    return current
                return None

            editor = self.wait(
                empty_editor, "Couldn’t verify a blank Notepad document."
            )
            pattern = editor.GetTextPattern()
        self.fresh_document = False
        if any(r.GetText(1) for r in pattern.GetSelection()):
            raise DesktopError("Clear the selection before inserting text.")
        before = pattern.DocumentRange.GetText(65536)
        if len(before) >= 65536:
            raise DesktopError("Choose a smaller document so edits can be verified.")
        text = self.enclave.vault.detokenize(value)
        if any(ord(ch) < 32 and ch not in "\r\n\t" for ch in text):
            raise DesktopError("Only plain text can be inserted.")
        self.check()
        if not editor.HasKeyboardFocus:
            raise DesktopError("The document lost focus.")
        # Send Unicode directly to the verified editor without changing the clipboard.
        target = editor.NativeWindowHandle
        if not target:
            raise DesktopError("Couldn’t address the Notepad editor.")
        text_norm = text.replace("\r\n", "\n").replace("\r", "\n")
        before_norm = before.replace("\r\n", "\n").replace("\r", "\n")
        send_payload = text_norm.replace("\n", "\r")
        raw = send_payload.encode("utf-16-le")
        for offset in range(0, len(raw), 2):
            self.check()
            if offset % 32 == 0 and not editor.HasKeyboardFocus:
                raise DesktopError("Typing stopped because the document lost focus.")
            unit = int.from_bytes(raw[offset : offset + 2], "little")
            # Windows 11 Notepad ignores WM_CHAR carriage returns. Send a
            # targeted Enter key pair to its editor, never to global focus.
            if unit == 13 and editor.ClassName == "RichEditD2DPT":
                messages = ((0x0100, 0x001C0001), (0x0101, 0xC01C0001))
            else:
                messages = ((0x0102, 1),)
            for message, flags in messages:
                if not ctypes.windll.user32.SendMessageTimeoutW(
                    target, message, unit, flags, 2, 500, None
                ):
                    raise DesktopError(
                        "Typing stopped. Check the document before retrying."
                    )

        after = ""

        def inserted():
            nonlocal after
            after = pattern.DocumentRange.GetText(65536)
            after_norm = after.replace("\r\n", "\n").replace("\r", "\n")
            return text_norm in after_norm and len(after_norm) == len(before_norm) + len(
                text_norm
            )

        self.wait(inserted, "Couldn’t verify the text. Check Notepad before retrying.")
        if not self._new_note and len(after) < 65536 and getattr(editor, "ProcessId", None):
            self.undo_record = NoteUndo(self.hwnd, editor.ProcessId, target, before, after)
        if not before_norm.strip("\n"):
            self._note_token = value
        return "Text inserted in Notepad"

    def write_generated_notepad(self, request: NotepadWriteRequest) -> str:
        """Generate requested text locally via Qwen and insert it directly into Notepad."""
        self.check()
        if self.app != "notepad":
            self.open_app("notepad")
        if request.new_document:
            self.fresh_document = True
        word_match = re.search(r"\b(\d{2,4})\s+words\b", request.prompt, re.I)
        max_tokens = (
            min(1500, max(350, int(word_match.group(1)) * 2))
            if word_match
            else 800
        )
        system = (
            "You are TaskDive's local writing assistant. Write the exact text, answer, "
            "letter, poem, explanation, or code requested by the user. Output only the final "
            "plain-text content ready to paste into Notepad: no preambles like 'Sure!', "
            "no markdown headings/bold markers unless useful for code, and never repeat sentences."
        )
        generated = ""
        try:
            with LlamaServerClient(VLMConfig(port=8080, timeout_seconds=75.0)) as client:
                generated = client.infer_text(
                    system, request.prompt, max_tokens=max_tokens
                )
        except VLMClientError as exc:
            raise DesktopError(str(exc)) from exc
        if not generated:
            raise DesktopError("Local model returned empty text. Try rephrasing.")
        if len(generated) > 8192:
            generated = generated[:8192].rsplit(" ", 1)[0]
        token = self.enclave.vault.tokenize("TEXT", generated)
        return self.type_text(token)

    def clear_notepad(self, request: ClearNotepadRequest) -> str:
        """Focus a running Notepad window and clear all content in the active tab."""
        self.check()
        if request.use_foreground:
            ctrl = self.auto.GetForegroundControl()
            if not ctrl or self.identify(ctrl) != "notepad":
                self.open_app("notepad", switch=True)
            else:
                self.app = "notepad"
                self.hwnd = ctrl.NativeWindowHandle
        elif self.app != "notepad":
            self.open_app("notepad", switch=True)
        editor = self.notepad_editor()
        pattern = editor.GetTextPattern()
        before = pattern.DocumentRange.GetText(65536)
        if not before.strip("\r\n"):
            self.fresh_document = False
            return "Notepad is already empty"
        target = self.window_target()
        self.dispatch("hotkey", target, "ctrl+a")
        self.dispatch("hotkey", target, "backspace")
        after = before

        def cleared():
            nonlocal after
            after = pattern.DocumentRange.GetText(65536)
            return not after.strip("\r\n")

        self.wait(cleared, "Couldn’t verify Notepad cleared. Retry with Notepad focused.")
        self.fresh_document = False
        if len(before) < 65536 and getattr(editor, "ProcessId", None):
            self.undo_record = NoteUndo(
                self.hwnd, editor.ProcessId, editor.NativeWindowHandle, before, after,
            )
        return "Cleared content in Notepad"

    def calculate(self, expression):
        if self.app != "calculator":
            self.open_app("calculator")
        ids = _calculator_button_ids(expression)
        needs_scientific = _requires_scientific_calculator(expression)

        def keypad(require_scientific=False):
            try:
                controls = self.tree.build_snapshot(self.hwnd).nodes
            except _COM_ERRORS:
                return None
            lookup = {node.element_id: node for node in controls}
            if require_scientific and "openParenthesisButton" not in lookup:
                return None
            if all(key in lookup for key in ids) and "CalculatorResults" in lookup:
                return lookup
            return None

        if needs_scientific and not keypad(require_scientific=True):
            def toggle_button():
                try:
                    snap = self.tree.build_snapshot(self.hwnd).nodes
                except _COM_ERRORS:
                    return None
                return next(
                    (node for node in snap if node.element_id == "TogglePaneButton"),
                    None,
                )

            toggle = None
            try:
                toggle = self.wait(
                    toggle_button, "Switch Calculator to Scientific mode and retry."
                )
            except DesktopError:
                toggle = None
            if toggle is not None and not keypad(require_scientific=True):
                self.click(toggle)

                def sci_item():
                    try:
                        items = self.tree.build_snapshot(self.hwnd).nodes
                    except _COM_ERRORS:
                        return None
                    return next(
                        (
                            item
                            for item in items
                            if item.element_id == "Scientific"
                            or "scientific calculator" in (item.name or "").lower()
                        ),
                        None,
                    )

                sci = self.wait(
                    sci_item, "Switch Calculator to Scientific mode and retry."
                )
                # Let the NavigationView drawer finish sliding before clicking Scientific.
                self.cancel.wait(0.2)
                sci = sci_item() or sci
                self.click(sci)

        controls = self.wait(
            lambda: keypad(require_scientific=needs_scientific),
            (
                "Switch Calculator to Scientific mode and retry."
                if needs_scientific
                else "Switch Calculator to Standard mode and retry."
            ),
        )
        clear = controls.get("clearButton") or controls.get("clearEntryButton")
        if not clear:
            raise DesktopError("Couldn’t find Calculator’s clear button.")
        self.click(clear, fast=True)
        for key in ids:
            self.click(controls[key], fast=True)
        self.check()

        def read_result():
            self.check()
            controls = keypad(require_scientific=needs_scientific)
            if controls and "CalculatorExpression" in controls:
                formula = controls["CalculatorExpression"].name
                if formula.rstrip().endswith("="):
                    display = (
                        controls["CalculatorResults"]
                        .name.removeprefix("Display is ")
                        .strip()
                    )
                    if matches_result(expression, display):
                        return display
            return None

        result = self.wait(read_result, "Couldn’t verify the Calculator display.")
        if not result or len(result) > 60:
            raise DesktopError("Check the result in Calculator.")
        return f"Calculator · {result}"

    def arrange(self, action):
        user = ctypes.windll.user32
        self.check()
        before = placement(self.hwnd)
        if action in WINDOW_ACTIONS:
            self.auto.ShowWindow(self.hwnd, WINDOW_ACTIONS[action])
            verify = {
                "minimize": lambda: user.IsIconic(self.hwnd),
                "maximize": lambda: user.IsZoomed(self.hwnd),
                "restore": lambda: (
                    not (user.IsIconic(self.hwnd) or user.IsZoomed(self.hwnd))
                ),
            }
            self.wait(verify[action], "Couldn’t verify the new window state.")
        else:
            from ctypes.wintypes import RECT

            area = RECT()
            if not user.SystemParametersInfoW(48, 0, ctypes.byref(area), 0):
                raise DesktopError("Couldn’t find the work area.")
            width = (area.right - area.left) // 2
            x = area.left if action == "snap_left" else area.right - width
            self.auto.ShowWindow(self.hwnd, 9)
            self.check()
            if not user.MoveWindow(
                self.hwnd, x, area.top, width, area.bottom - area.top, True
            ):
                raise DesktopError("Couldn’t move that window.")
            self.wait(
                lambda: abs(self.auto.GetWindowRect(self.hwnd).left - x) < 12,
                "Couldn’t verify window position.",
            )
        after = placement(self.hwnd)
        if before and after and before != after:
            window = self.auto.ControlFromHandle(self.hwnd)
            self.undo_record = WindowUndo(self.hwnd, window.ProcessId, before, after)
        return f"{self.app.title()} · {action.replace('_', ' ')}"

    def execute_shortcut(self, step: ShortcutRequest) -> str:
        """Execute an allowlisted shortcut fast across global OS or any focused/named app."""
        keys = tuple(step.keys.split("+"))
        user = ctypes.windll.user32
        if step.app:
            self.open_app(step.app, switch=not step.launch)
        elif step.is_global:
            self.check()
            self.input.hotkey(*keys)
            self.cancel.wait(0.05)
            return step.label

        if not step.app:
            target_hwnd = step.hwnd or self.hwnd or int(user.GetForegroundWindow() or 0)
            if target_hwnd and user.IsWindow(target_hwnd):
                if user.GetForegroundWindow() != target_hwnd:
                    _focus_win32_window(hwnd=target_hwnd)
                    self.wait(
                        lambda: self.auto.GetForegroundWindow() == target_hwnd,
                        "Couldn’t focus the target window.",
                        timeout=0.6,
                    )
                self.hwnd = target_hwnd
                try:
                    detected = self.identify(self.auto.ControlFromHandle(target_hwnd))
                except _COM_ERRORS:
                    detected = ""
                self.app = detected or self.app or "active window"
            else:
                control = self.auto.GetForegroundControl()
                if control is None or not control.NativeWindowHandle:
                    raise DesktopError("Focus a window before running a shortcut.")
                self.hwnd = control.NativeWindowHandle
                self.app = self.identify(control) or "active window"

        self.check()
        if step.keys == "alt+f4":
            closing_hwnd = self.hwnd
            self.input.hotkey(*keys)
            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and not self.cancel.is_set():
                if not user.IsWindow(closing_hwnd) or user.GetForegroundWindow() != closing_hwnd:
                    break
                self.cancel.wait(0.03)
            self.hwnd = 0
            return "Closed window (Alt+F4)"

        if step.keys in {"ctrl+c", "ctrl+x"}:
            seq = user.GetClipboardSequenceNumber()
            self.dispatch("hotkey", self.window_target(), step.keys)
            deadline = time.monotonic() + 0.45
            while time.monotonic() < deadline and not self.cancel.is_set():
                if user.GetClipboardSequenceNumber() != seq:
                    return f"{step.label} ({step.keys.upper()})"
                self.cancel.wait(0.025)
            return f"{step.label} ({step.keys.upper()})"

        self.dispatch("hotkey", self.window_target(), step.keys)
        if step.keys == "ctrl+w":
            self.cancel.wait(0.05)
        return f"{step.label} ({step.keys.upper()})"

    def perform(self, step: Action | Document | Timer | ColorMode | CameraPhoto | GmailMessage | WhatsAppMessage | WhatsAppAction | ControlRequest | ControlSequence | MediaRequest | Drawing | BackgroundRequest | ViewCommand | NotepadWriteRequest | ClearNotepadRequest | NewNote | SaveNote | SendNote | ShortcutRequest):
        self.undo_record = None
        if isinstance(step, ShortcutRequest):
            return self.execute_shortcut(step)
        if isinstance(step, NewNote):
            self._new_note = open_note(self, installed_program("notepad"))
            return "Opened a new file in Documents/TaskDive"
        if isinstance(step, (SaveNote, SendNote)):
            self.check()
            if not self._note_token:
                raise DesktopError("No verified new note to save or send.")
            text = self.enclave.vault.detokenize(self._note_token)
            text = text.replace("\r\n", "\n").replace("\r", "\n")
            if isinstance(step, SaveNote):
                if not self._new_note:
                    raise DesktopError("No new Notepad file to save.")
                self._saved_note = save_note(self, self._new_note, text)
                self._new_note = None
                return f"Saved Documents/TaskDive/{self._saved_note.name}"
            if not self._saved_note:
                raise DesktopError("No verified saved file to send.")
            path, self._saved_note = self._saved_note, None
            return WhatsAppSender(self).send_note(step.recipient, step.web, path, text)
        if isinstance(step, ClearNotepadRequest):
            return self.clear_notepad(step)
        if isinstance(step, NotepadWriteRequest):
            return self.write_generated_notepad(step)
        if isinstance(step, Document):
            return create_document(self, step, installed_program(step.app))
        if isinstance(step, Timer):
            return start_timer(self, step)
        if isinstance(step, ColorMode):
            return set_color_mode(self, step)
        if isinstance(step, CameraPhoto):
            return take_photo(self)
        if isinstance(step, GmailMessage):
            return GmailSender(self).send(step)
        if isinstance(step, ViewCommand):
            self.hwnd = step.hwnd
            self.check()
            self.app = self.identify(self.auto.ControlFromHandle(self.hwnd)) or "window"
            before = self.frame()
            self.dispatch("hotkey", self.window_target(), _VIEW[step.operation])
            self.wait_for_change(before, "No visible change detected.")
            return f"{self.app.title()} · {step.operation}"
        if isinstance(step, BackgroundRequest):
            return background_action(self, step.control)
        if isinstance(step, Drawing):
            return draw(self, step)
        if isinstance(step, ControlSequence):
            return control_sequence(self, step.controls)
        if isinstance(step, MediaRequest):
            return MediaPlayer(self).perform(step)
        if isinstance(step, WhatsAppMessage):
            return WhatsAppSender(self).send(step)
        if isinstance(step, WhatsAppAction):
            return WhatsAppController(self).perform(step)
        if isinstance(step, ControlRequest):
            return control_action(self, step)
        action = step.action
        if action in {"open", "switch"}:
            return self.open_app(step.value, switch=action == "switch")
        if action == "close":
            try:
                return close_desktop_app(step.value)
            except AppLaunchError as exc:
                raise DesktopError(str(exc)) from exc
        if action == "calculate":
            return self.calculate(step.value)
        if not self.hwnd:
            control = self.auto.GetForegroundControl()
            self.app = self.identify(control) or "window"
            self.hwnd = control.NativeWindowHandle if control else 0
            if not self.hwnd:
                raise DesktopError("Name an app first, for example ‘Open Notepad’.")
        self.check()
        if action == "type":
            return self.type_text(step.value)
        if action in WINDOW_ACTIONS or action in {"snap_left", "snap_right"}:
            return self.arrange(action)
        before = self.frame()
        target = self.window_target()
        if action == "click":
            if step.value.lower() not in MENUS or self.app not in {
                "notepad",
                "paint",
                "word",
                "excel",
                "powerpoint",
            }:
                raise DesktopError(
                    "Choose a supported app menu, such as File, Edit or View."
                )
            nodes = self.tree.build_snapshot(self.hwnd).nodes
            self.click(menu_target(nodes, step.value))
        elif action in {"scroll_up", "scroll_down"}:
            front = self.auto.ControlFromPoint(*target.bounds.center)
            if not front or front.GetTopLevelControl().NativeWindowHandle != self.hwnd:
                raise DesktopError("The window is covered.")
            self.dispatch("scroll", target, "5" if action == "scroll_up" else "-5")
        elif action in SHORTCUTS:
            if self.app == "notepad" and action in {"select_all", "copy", "undo", "redo"}:
                editor = self.notepad_editor()
                pattern = editor.GetTextPattern()
                if action == "select_all":
                    document = pattern.DocumentRange.GetText(65536).rstrip("\r\n")
                    if not document:
                        raise DesktopError("The document is empty.")
                    self.dispatch("hotkey", target, SHORTCUTS[action])

                    def selected_all():
                        self.check()
                        selection = pattern.GetSelection()
                        return (
                            len(selection) == 1
                            and selection[0].GetText(65536).rstrip("\r\n") == document
                        )

                    self.wait(selected_all, "Couldn’t verify the selection.")
                    return "All text selected in Notepad"
                if action == "copy":
                    if not any(r.GetText(1) for r in pattern.GetSelection()):
                        raise DesktopError("Select text before copying.")
                    sequence = ctypes.windll.user32.GetClipboardSequenceNumber()
                    self.dispatch("hotkey", target, "ctrl+c")
                    self.wait(
                        lambda: (
                            ctypes.windll.user32.GetClipboardSequenceNumber()
                            != sequence
                        ),
                        "Couldn’t verify the copy.",
                    )
                    return "Selection copied"
            elif (
                action == "new_tab"
                and self.app in {"excel", "word", "powerpoint"}
                and self._office_new_blank()
            ):
                self.wait_for_change(before, "No visible change detected.")
                return f"{self.app.title()} · {action.replace('_', ' ')}"
            key = (
                "ctrl+n"
                if self.app in {"notepad", "excel", "word", "powerpoint"}
                and action == "new_tab"
                else SHORTCUTS[action]
            )
            self.dispatch("hotkey", target, key)
            if action in {"select_all", "copy", "undo", "redo"}:
                return f"{self.app.title()} · {action.replace('_', ' ')}"
        else:
            raise DesktopError("Unsupported operation.")
        self.wait_for_change(before, "No visible change detected.")
        return f"{self.app.title()} · {action.replace('_', ' ')}"

    def _office_new_blank(self) -> bool:
        """Click the Start-screen Blank workbook/document/presentation tile when visible."""
        wanted = {
            "excel": "blank workbook",
            "word": "blank document",
            "powerpoint": "blank presentation",
        }[self.app]
        walk = getattr(self.auto, "WalkControl", None)
        if not callable(walk):
            return False

        def scan_backstage():
            title = ""
            backstage = False
            saw_com_error = False
            found_ctrl = None
            try:
                root = self.auto.ControlFromHandle(self.hwnd) if self.hwnd else None
                if root is None:
                    return "", False, True, None
                title = (getattr(root, "Name", "") or "").strip()
                for ctrl, _ in walk(root, maxDepth=10):
                    try:
                        ctype = ctrl.ControlTypeName
                        name = (ctrl.Name or "").strip().casefold()
                        offscreen = getattr(ctrl, "IsOffscreen", False)
                        enabled = getattr(ctrl, "IsEnabled", True)
                    except _COM_ERRORS:
                        saw_com_error = True
                        continue
                    if name in {"home", "new", "open", wanted} and not offscreen:
                        backstage = True
                    if (
                        ctype in {"ButtonControl", "ListItemControl", "MenuItemControl"}
                        and not offscreen
                        and enabled
                        and name == wanted
                    ):
                        found_ctrl = ctrl
                        break
            except _COM_ERRORS:
                saw_com_error = True
            return title, backstage, saw_com_error, found_ctrl

        # Wait up to 6.0s for a cold-launched Office Backstage Start screen to paint.
        for attempt in range(30):
            self.check()
            title, backstage, saw_com_error, ctrl = scan_backstage()
            if ctrl is not None:
                used_pointer = False
                activated = False
                try:
                    box = getattr(ctrl, "BoundingRectangle", None)
                    if box and box.right > box.left and box.bottom > box.top:
                        cx = (box.left + box.right) // 2
                        cy = (box.top + box.bottom) // 2
                        self.input.move_to(cx, cy)
                        self.input.click(cx, cy)
                        used_pointer = True
                        activated = True
                except _COM_ERRORS:
                    pass
                if not activated:
                    try:
                        invoke = getattr(ctrl, "GetInvokePattern", None)
                        pattern = invoke() if callable(invoke) else None
                        if pattern is not None:
                            pattern.Invoke()
                            activated = True
                    except _COM_ERRORS:
                        pass
                if activated:
                    if not used_pointer:
                        return True
                    # Wait briefly for the Backstage tile to open the blank editor;
                    # if the first click only focused the window, retry once cleanly.
                    for wait_idx in range(10):
                        time.sleep(0.2)
                        self.check()
                        cur_title, still_backstage, _, still_ctrl = scan_backstage()
                        if " - " in cur_title or (
                            not still_backstage and still_ctrl is None
                        ):
                            return True
                        if wait_idx == 3 and still_ctrl is not None:
                            try:
                                b2 = getattr(still_ctrl, "BoundingRectangle", None)
                                if b2 and b2.right > b2.left and b2.bottom > b2.top:
                                    self.input.move_to(
                                        (b2.left + b2.right) // 2,
                                        (b2.top + b2.bottom) // 2,
                                    )
                                    self.input.click(
                                        (b2.left + b2.right) // 2,
                                        (b2.top + b2.bottom) // 2,
                                    )
                            except _COM_ERRORS:
                                pass
                    return True
            if " - " in title and not backstage and not saw_com_error:
                return False
            time.sleep(0.2)
        return False
