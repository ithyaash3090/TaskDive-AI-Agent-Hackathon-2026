"""OS Kinematics Executor with strictly keystroke-time token re-hydration."""

from __future__ import annotations

import ctypes
import shutil
import subprocess
import sys
import time
from typing import Any, Protocol

from pydantic import BaseModel, Field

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


class PyAutoGUIBackend:
    """Lazy-loaded PyAutoGUI backend for smooth pointer kinematics and keystrokes."""

    def __init__(self) -> None:
        self._pag: Any = None

    def _get_pag(self) -> Any:
        if self._pag is None:
            import pyautogui

            pyautogui.FAILSAFE = True
            self._pag = pyautogui
        return self._pag

    def move_to(self, x: int, y: int, duration: float = 0.12) -> None:
        self._get_pag().moveTo(x, y, duration=max(0.0, duration))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self._get_pag().click(x=x, y=y, button=button, clicks=clicks)

    def write_text(self, text: str, interval: float = 0.01) -> None:
        self._get_pag().write(text, interval=max(0.0, interval))

    def press_key(self, key: str) -> None:
        self._get_pag().press(key)

    def hotkey(self, *keys: str) -> None:
        if keys:
            self._get_pag().hotkey(*keys)

    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> None:
        self._get_pag().scroll(clicks, x=x, y=y)

    def launch_app(self, app_name: str) -> None:
        """Launch a benign standalone desktop application without invoking a shell."""
        cleaned = app_name.strip().lower()
        if not cleaned or any(ch in cleaned for ch in (" ", "&", "|", ";", ">", "<")):
            raise ValueError(f"Unsupported desktop launch target '{app_name}'.")
        exe_name = SAFE_WINDOWS_EXES.get(cleaned, cleaned)
        resolved = shutil.which(exe_name) or exe_name
        before_fg = 0
        if sys.platform == "win32":
            before_fg = int(ctypes.windll.user32.GetForegroundWindow())
        flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(
            subprocess, "CREATE_NEW_PROCESS_GROUP", 0
        )
        subprocess.Popen([resolved], shell=False, creationflags=flags)
        if sys.platform == "win32":
            deadline = time.monotonic() + 2.2
            while time.monotonic() < deadline:
                if int(ctypes.windll.user32.GetForegroundWindow()) not in (0, before_fg):
                    time.sleep(0.25)
                    return
                time.sleep(0.1)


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
            if self.post_action_delay_s > 0.0:
                time.sleep(max(self.post_action_delay_s, 0.7))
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
