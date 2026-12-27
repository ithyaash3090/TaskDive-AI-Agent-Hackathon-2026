"""OS Kinematics Executor with strictly keystroke-time token re-hydration."""

from __future__ import annotations

import ctypes
import sys
import time
from typing import Any, Protocol

from pydantic import BaseModel, Field

from taskdive.agents.app_launcher import (
    DesktopAppResolver,
    LaunchResolution,
    close_desktop_app,
    execute_launch_resolution,
)
from taskdive.bus import InMemoryEventBus
from taskdive.enclave.vault import EphemeralTokenVault
from taskdive.guard.policy import ApprovalHandler, PolicyGate
from taskdive.schemas import (
    ApprovalDecision,
    EventTopic,
    ExecutionEvent,
    PlannedStep,
)


SAFE_WINDOWS_EXES: dict[str, str] = {
    "notepad": "notepad.exe",
    "notepad.exe": "notepad.exe",
    "calc": "calc.exe",
    "calc.exe": "calc.exe",
    "calculator": "calc.exe",
    "mspaint": "mspaint.exe",
    "mspaint.exe": "mspaint.exe",
    "paint": "mspaint.exe",
    "explorer": "explorer.exe",
    "explorer.exe": "explorer.exe",
    "wordpad": "write.exe",
    "write.exe": "write.exe",
}


class OSBackend(Protocol):
    """Protocol for OS pointer and keyboard dispatchers (SendInput / PyAutoGUI)."""

    def move_to(self, x: int, y: int, duration: float = 0.12) -> None: ...

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None: ...

    def write_text(self, text: str, interval: float = 0.01) -> None: ...

    def press_key(self, key: str) -> None: ...

    def hotkey(self, *keys: str) -> None: ...

    def scroll(
        self, clicks: int, x: int | None = None, y: int | None = None
    ) -> None: ...


def _win32_send_unicode_text(text: str) -> bool:
    """Inject arbitrary Unicode text fast via Win32 SendInput KEYEVENTF_UNICODE."""
    if sys.platform != "win32" or not text:
        return False

    class _MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", ctypes.c_long),
            ("dy", ctypes.c_long),
            ("mouseData", ctypes.c_ulong),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", ctypes.c_ushort),
            ("wScan", ctypes.c_ushort),
            ("dwFlags", ctypes.c_ulong),
            ("time", ctypes.c_ulong),
            ("dwExtraInfo", ctypes.c_size_t),
        ]

    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT)]

    class _INPUT(ctypes.Structure):
        _fields_ = [("type", ctypes.c_ulong), ("u", _INPUT_UNION)]

    events: list[_INPUT] = []
    for ch in text:
        if ch == "\r":
            continue
        if ch == "\n":
            for flags in (0, 0x0002):
                events.append(_INPUT(1, _INPUT_UNION(ki=_KEYBDINPUT(0x0D, 0, flags, 0, 0))))
            continue
        encoded = ch.encode("utf-16-le")
        for idx in range(0, len(encoded), 2):
            unit = int.from_bytes(encoded[idx : idx + 2], "little")
            for flags in (0x0004, 0x0004 | 0x0002):
                events.append(_INPUT(1, _INPUT_UNION(ki=_KEYBDINPUT(0, unit, flags, 0, 0))))

    if not events:
        return True
    cb_size = ctypes.sizeof(_INPUT)
    user32 = ctypes.windll.user32
    for offset in range(0, len(events), 120):
        chunk = events[offset : offset + 120]
        arr = (_INPUT * len(chunk))(*chunk)
        sent = int(user32.SendInput(len(chunk), arr, cb_size))
        if sent == 0:
            return False
        if offset + 120 < len(events):
            time.sleep(0.008)
    return True


def _focus_win32_window(hwnd: int | None = None, window_title: str = "") -> bool:
    """Bring a target Win32 window to the foreground, restoring it if minimized."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        target_hwnd = int(hwnd or 0)
        if target_hwnd <= 0 and window_title:
            query = window_title.strip().lower()
            matched: list[int] = []

            @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
            def _enum_cb(cand_hwnd: int, _lparam: int) -> bool:
                if not user32.IsWindowVisible(cand_hwnd):
                    return True
                length = user32.GetWindowTextLengthW(cand_hwnd)
                if length <= 0:
                    return True
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(cand_hwnd, buf, length + 1)
                title = buf.value.strip().lower()
                if query in title and "taskdive" not in title:
                    matched.append(int(cand_hwnd))
                    return False
                return True

            user32.EnumWindows(_enum_cb, 0)
            if matched:
                target_hwnd = matched[0]

        if target_hwnd <= 0 or not user32.IsWindow(target_hwnd):
            return False

        # SW_RESTORE = 9
        if user32.IsIconic(target_hwnd):
            user32.ShowWindow(target_hwnd, 9)

        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        if fg_hwnd == target_hwnd:
            return True

        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        cur_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        attached = False
        if fg_tid and fg_tid != cur_tid:
            attached = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
        try:
            user32.BringWindowToTop(target_hwnd)
            ok = bool(user32.SetForegroundWindow(target_hwnd))
        finally:
            if attached:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        return ok
    except Exception:
        return False


def _wait_for_app_window(app_name: str, timeout_s: float = 2.0) -> bool:
    """Poll briefly until a launched app window appears and receives focus."""
    if sys.platform != "win32" or not app_name.strip():
        return False
    deadline = time.monotonic() + max(0.2, timeout_s)
    query = app_name.strip().lower()
    while time.monotonic() < deadline:
        if _focus_win32_window(window_title=query):
            return True
        time.sleep(0.12)
    return False


class PyAutoGUIBackend:
    """Lazy-loaded PyAutoGUI backend for smooth pointer kinematics and keystrokes."""

    def __init__(self, app_resolver: DesktopAppResolver | None = None) -> None:
        self._pag: Any = None
        self._app_resolver = app_resolver or DesktopAppResolver()
        self.last_launch: LaunchResolution | None = None

    def focus_window(self, hwnd: int | None = None, window_title: str = "") -> bool:
        """Ensure target window is foregrounded before dispatching OS input."""
        return _focus_win32_window(hwnd=hwnd, window_title=window_title)

    def _get_pag(self) -> Any:
        if self._pag is None:
            import pyautogui

            pyautogui.FAILSAFE = True
            pyautogui.PAUSE = 0.0
            self._pag = pyautogui
        return self._pag

    def move_to(self, x: int, y: int, duration: float = 0.12) -> None:
        self._get_pag().moveTo(x, y, duration=max(0.0, duration))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self._get_pag().click(x=x, y=y, button=button, clicks=clicks)

    def write_text(self, text: str, interval: float = 0.01) -> None:
        if self._pag is None and _win32_send_unicode_text(text):
            return
        pag = self._get_pag()
        lines = text.splitlines()
        if not lines and "\n" in text:
            pag.press("enter")
            return
        for idx, line in enumerate(lines or [text]):
            if line:
                pag.write(line, interval=max(0.0, interval))
            if idx + 1 < len(lines) or text.endswith("\n"):
                pag.press("enter")

    def press_key(self, key: str) -> None:
        self._get_pag().press(key)

    def hotkey(self, *keys: str) -> None:
        if keys:
            self._get_pag().hotkey(*keys)

    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> None:
        self._get_pag().scroll(clicks, x=x, y=y)

    def launch_app(self, app_name: str) -> None:
        """Launch a native desktop app or fall back to its web app in a browser."""
        resolution = self._app_resolver.resolve_launch_plan(app_name)
        self.last_launch = resolution
        before_fg = 0
        if sys.platform == "win32":
            before_fg = int(ctypes.windll.user32.GetForegroundWindow())
        execute_launch_resolution(resolution)
        if sys.platform == "win32":
            deadline = time.monotonic() + (
                2.8 if resolution.kind == "browser_url" else 2.2
            )
            while time.monotonic() < deadline:
                if int(ctypes.windll.user32.GetForegroundWindow()) not in (
                    0,
                    before_fg,
                ):
                    time.sleep(0.25)
                    return
                time.sleep(0.04)

    def close_app(self, app_name: str) -> str:
        """Close only windows belonging to app_name safely."""
        return close_desktop_app(app_name)


class ExecutionOutcome(BaseModel):
    """Sanitized result of executing a single PlannedStep (never stores raw PII)."""

    step_id: str
    executed: bool
    action_type: str
    target_point: tuple[int, int] | None = None
    rehydrated_char_count: int = 0
    elapsed_ms: float = Field(ge=0.0)
    detail: str = ""


class OSKinematicsExecutor:
    """Policy-gated executor that re-hydrates PII tokens strictly at keystroke time."""

    def __init__(
        self,
        vault: EphemeralTokenVault | None = None,
        policy_gate: PolicyGate | None = None,
        backend: OSBackend | None = None,
        bus: InMemoryEventBus | None = None,
        move_duration_s: float = 0.12,
        keystroke_interval_s: float = 0.01,
        post_action_delay_s: float = 0.0,
    ) -> None:
        self.vault = vault or EphemeralTokenVault()
        self.policy_gate = policy_gate or PolicyGate(bus=bus)
        self.backend: OSBackend = backend or PyAutoGUIBackend()
        self._bus = bus
        self.move_duration_s = move_duration_s
        self.keystroke_interval_s = keystroke_interval_s
        self.post_action_delay_s = max(0.0, post_action_delay_s)

    def execute_step(
        self,
        step: PlannedStep,
        *,
        approval_decision: ApprovalDecision | None = None,
        approval_handler: ApprovalHandler | None = None,
        run_id: str | None = None,
    ) -> ExecutionOutcome:
        """Gate step through PolicyGate and dispatch OS kinematics if allowed."""
        start = time.perf_counter()

        if approval_decision is not None:
            gate = self.policy_gate.apply_decision(
                step, approval_decision, run_id=run_id
            )
        else:
            gate = self.policy_gate.gate_step(
                step,
                approval_handler=approval_handler,
                run_id=run_id,
            )

        if not gate.allowed or step.target is None:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
            return ExecutionOutcome(
                step_id=step.step_id,
                executed=False,
                action_type=step.action_type,
                target_point=step.target.bounds.center if step.target else None,
                elapsed_ms=elapsed_ms,
                detail=gate.reason,
            )

        tx, ty = step.target.bounds.center
        action = step.action_type.strip().lower()
        rehydrated_chars = 0

        if action not in {"launch", "open", "open_app", "read", "inspect", "noop"}:
            focus_fn = getattr(self.backend, "focus_window", None)
            if callable(focus_fn):
                raw_hwnd = step.target.properties.get("hwnd")
                target_hwnd = int(raw_hwnd) if isinstance(raw_hwnd, int) else None
                if target_hwnd or step.target.window_title:
                    focus_fn(
                        hwnd=target_hwnd,
                        window_title=step.target.window_title,
                    )

        if action in {"click", "left_click", "submit", "press"}:
            self.backend.move_to(tx, ty, duration=self.move_duration_s)
            self.backend.click(tx, ty, button="left", clicks=1)
        elif action == "double_click":
            self.backend.move_to(tx, ty, duration=self.move_duration_s)
            self.backend.click(tx, ty, button="left", clicks=2)
        elif action == "right_click":
            self.backend.move_to(tx, ty, duration=self.move_duration_s)
            self.backend.click(tx, ty, button="right", clicks=1)
        elif action in {"hover", "move"}:
            self.backend.move_to(tx, ty, duration=self.move_duration_s)
        elif action in {"type", "input", "fill", "enter_text"}:
            if step.target.element_id != "focused_window":
                self.backend.move_to(tx, ty, duration=self.move_duration_s)
                self.backend.click(tx, ty, button="left", clicks=1)
            payload = gate.effective_payload or ""
            # Keystroke-time only re-hydration; raw_text stays local to this scope.
            raw_text = self.vault.detokenize(payload)
            rehydrated_chars = len(raw_text)
            if raw_text:
                self.backend.write_text(raw_text, interval=self.keystroke_interval_s)
            if self.post_action_delay_s > 0.0:
                time.sleep(self.post_action_delay_s * 0.5)
        elif action in {"launch", "open", "open_app"}:
            app_name = self.vault.detokenize(gate.effective_payload or "").strip()
            launch_fn = getattr(self.backend, "launch_app", None)
            if callable(launch_fn):
                launch_fn(app_name)
            else:
                self.backend.hotkey("win", "r")
                if self.post_action_delay_s > 0.0:
                    time.sleep(0.15)
                self.backend.write_text(app_name, interval=self.keystroke_interval_s)
                self.backend.press_key("enter")
            if self.post_action_delay_s > 0.0 and not _wait_for_app_window(
                app_name, timeout_s=2.0
            ):
                time.sleep(max(self.post_action_delay_s, 0.7))
        elif action in {"close", "close_app", "quit_app"}:
            app_name = self.vault.detokenize(gate.effective_payload or "").strip()
            close_fn = getattr(self.backend, "close_app", None)
            if not callable(close_fn):
                raise ValueError(f"Close app target '{app_name}' not supported cleanly.")
            close_fn(app_name)
            if self.post_action_delay_s > 0.0:
                time.sleep(0.25)
        elif action == "key":
            if gate.effective_payload:
                self.backend.press_key(gate.effective_payload)
            if self.post_action_delay_s > 0.0:
                time.sleep(self.post_action_delay_s)
        elif action == "hotkey":
            if gate.effective_payload:
                keys = [
                    k.strip() for k in gate.effective_payload.split("+") if k.strip()
                ]
                self.backend.hotkey(*keys)
            if self.post_action_delay_s > 0.0:
                time.sleep(self.post_action_delay_s)
        elif action == "scroll":
            amount = int(gate.effective_payload or -3)
            self.backend.scroll(amount, x=tx, y=ty)
        elif action in {"read", "inspect", "noop"}:
            pass
        else:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
            return ExecutionOutcome(
                step_id=step.step_id,
                executed=False,
                action_type=step.action_type,
                target_point=(tx, ty),
                elapsed_ms=elapsed_ms,
                detail=f"Unsupported action_type '{step.action_type}'.",
            )

        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
        if self._bus is not None and run_id:
            self._bus.publish(
                ExecutionEvent(
                    topic=EventTopic.ACTION_EXECUTED,
                    run_id=run_id,
                    source_agent="executor",
                    payload={
                        "step_id": step.step_id,
                        "action_type": step.action_type,
                        "target_point": [tx, ty],
                        "rehydrated_char_count": rehydrated_chars,
                        "elapsed_ms": elapsed_ms,
                    },
                )
            )

        return ExecutionOutcome(
            step_id=step.step_id,
            executed=True,
            action_type=step.action_type,
            target_point=(tx, ty),
            rehydrated_char_count=rehydrated_chars,
            elapsed_ms=elapsed_ms,
            detail=f"Executed {step.action_type} at ({tx}, {ty}).",
        )
