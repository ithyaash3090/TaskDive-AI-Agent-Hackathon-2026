"""Bridge the native TaskDive session to local inference and Windows input."""

from __future__ import annotations

import threading

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal

from taskdive import AgentState, EventTopic, ExecutionEvent
from taskdive.agents.app_controls import ControlRequest, MissingNavigationTarget
from taskdive.agents.app_launcher import AppLaunchError
from taskdive.agents.desktop_language import RejectedCommand
from taskdive.agents.documents import Document
from taskdive.agents.appearance import ColorMode
from taskdive.agents.timers import Timer
from taskdive.agents.media_controls import MediaRequest
from taskdive.agents.desktop_plan import (
    NLP_CONFIG,
    DesktopError,
    start_language_server,
)
from taskdive.agents.in_app import ControlSequence, InAppTask, NotepadWriteRequest, SaveNote, SendNote, desktop_steps
from taskdive.agents.windows_desktop import AppInput, WindowsDesktop
from taskdive.agents.personal import FileQuery, ScheduledCommand, find_files
from taskdive.agents.task_undo import NoteUndo, WindowUndo
from taskdive.hud.personal import PersonalTools
from taskdive.enclave import PIIEnclave
from taskdive.graph.vlm_client import (
    LlamaServerClient,
    VLMClientError,
    VLMTimeoutError,
    VLMUnavailableError,
)

__all__ = ["DesktopRunner", "LlamaServerClient", "NLP_CONFIG", "start_language_server"]


class DesktopRunner(QObject):
    release_focus = pyqtSignal(str, object)
    files_ready = pyqtSignal(str, object, bool)

    def __init__(self, window, *, vision_fallback=None):
        super().__init__(window)
        self.window = window
        self.session = window.session
        self.bus = self.session.bus
        self.vision_fallback = vision_fallback
        self.stop = threading.Event()
        self.input_lock = threading.Lock()
        self.undo = None
        self.tools = PersonalTools(self)
        self.files_ready.connect(self._files_ready, Qt.QueuedConnection)
        self.session.commandRequested.connect(self.start)
        self.session.changed.connect(self._state_changed)
        self.release_focus.connect(self._hide, Qt.QueuedConnection)
        self.window.mode.setText(
            "Hybrid (Local NLP + Vision)"
            if vision_fallback is not None
            else "Local NLP"
        )

    def start(self, run_id, command):
        self.stop = threading.Event()
        try:
            prepared = self.tools.prepare(command)
        except RejectedCommand as exc:
            self._publish(run_id, AgentState.FAILED, str(exc))
            return
        except Exception:
            self._publish(run_id, AgentState.FAILED, "Couldn’t prepare this command.")
            return
        if isinstance(prepared, str):
            self._publish(run_id, AgentState.COMPLETED, prepared)
            return
        if not isinstance(prepared, FileQuery):
            self.undo = None
        threading.Thread(
            target=self._run, args=(run_id, command, self.stop, prepared), daemon=True
        ).start()

    def _files_ready(self, run_id, matches, limited):
        if run_id == self.session.run_id and self.session.active:
            self.tools.show_files(matches, limited)
            self._publish(run_id, AgentState.COMPLETED, f"Found {len(matches)} files")

    def cancel(self):
        self.stop.set()
        self.window.stop_key.release()

    def _hide(self, run_id, ready):
        if self.session.run_id == run_id and self.session.active:
            if not self.window.stop_key.register(self.window):
                self.stop.set()
                self._publish(
                    run_id,
                    AgentState.FAILED,
                    "Escape is unavailable. Free the shortcut and retry.",
                )
                ready.set()
                return
            self.window.hide()
        QTimer.singleShot(180, ready.set)

    def _state_changed(self):
        if not self.session.active:
            self.window.stop_key.release()
        if self.session.state == AgentState.INTERRUPTED:
            self.cancel()
        if self.session.state == AgentState.FAILED:
            self.window.present()
        elif self.session.state == AgentState.COMPLETED:
            self.window.setAttribute(Qt.WA_ShowWithoutActivating, True)
            self.window.show()
            self.window.setAttribute(Qt.WA_ShowWithoutActivating, False)
            completed = self.session.run_id

            def dismiss():
                if (
                    self.window.hotkey.hwnd
                    and self.session.run_id == completed
                    and not self.window.isActiveWindow()
                ):
                    self.window.hide()

            QTimer.singleShot(2400, dismiss)

    def _publish(self, run_id, state, detail):
        self.bus.publish(
            ExecutionEvent(
                topic=EventTopic.AGENT_STATE_CHANGED,
                run_id=run_id,
                source_agent="desktop",
                payload={"state": state.value, "detail": detail},
            )
        )

    def _run(self, run_id, command, stop, prepared=None):
        enclave = PIIEnclave()
        started_execution = False
        progress = None
        try:
            if isinstance(prepared, ScheduledCommand):
                # Rebuild with this worker's vault. Never route a failed scheduled
                # command to a different foreground window or a vision retry.
                prepared = prepared.plan(enclave)
            if isinstance(prepared, FileQuery):
                self._publish(run_id, AgentState.GROUNDING, "Searching local files…")
                matches, limited = find_files(prepared, stop)
                if not stop.is_set():
                    self.files_ready.emit(run_id, matches, limited)
                return
            import uiautomation as auto

            self._publish(run_id, AgentState.GROUNDING, "Interpreting request…")
            # Only the operator's literal request can authorize this action. It is
            # deliberately absent from the model's Action schema and tool list.
            steps = prepared or desktop_steps(
                command, enclave, foreground=getattr(self.window, "last_external_hwnd", None)
            )
            if stop.is_set():
                return
            with self.input_lock, auto.UIAutomationInitializerInThread():
                if stop.is_set():
                    return
                started_execution = True
                if self.vision_fallback is not None and any(
                    isinstance(step, NotepadWriteRequest)
                    or (isinstance(step, Document) and step.needs_model) for step in steps
                ):
                    self._publish(run_id, AgentState.GROUNDING, "Preparing local writing model…")
                    self.vision_fallback.ensure_vlm_ready()
                    if stop.is_set():
                        return
                ready = threading.Event()
                self.release_focus.emit(run_id, ready)
                if not ready.wait(4) or stop.is_set():
                    raise DesktopError("TaskDive couldn’t release focus.")
                desktop = WindowsDesktop(auto, stop, enclave)
                for index, step in enumerate(steps, 1):
                    if stop.is_set():
                        return
                    if isinstance(step, (NoteUndo, WindowUndo)):
                        result = step.restore(desktop)
                        continue
                    if isinstance(step, InAppTask):
                        if self.vision_fallback is None:
                            raise DesktopError("Try naming a visible control or use Hybrid mode.")
                        self._publish(run_id, AgentState.GROUNDING, "Finding the requested window…")
                        app_input = (
                            AppInput(desktop, step.app, hwnd=step.hwnd)
                            if step.hwnd else AppInput(desktop, step.app)
                        )
                        app_input.check()
                        self._publish(run_id, AgentState.GROUNDING, "Checking controls inside the app…")
                        self.vision_fallback.run_sync(
                            run_id, step.task, target_hwnd=desktop.hwnd, app_input=app_input
                        )
                        return
                    stage = {
                        ColorMode: "Verifying Windows color mode",
                        Timer: "Setting and checking the Clock timer",
                        MediaRequest: "Checking media playback",
                        ControlRequest: "Checking the requested control",
                        ControlSequence: "Checking app controls",
                        Document: "Creating and checking a local draft",
                        NotepadWriteRequest: "Writing in Notepad",
                        SaveNote: "Saving and checking the file",
                        SendNote: "Attaching the file in WhatsApp",
                    }.get(type(step))
                    progress = f"Step {index} of {len(steps)}"
                    if stage:
                        progress += f" · {stage}"
                    self._publish(run_id, AgentState.EXECUTING, progress)
                    try:
                        result = desktop.perform(step)
                    except MissingNavigationTarget as missing:
                        if (
                            not isinstance(step, (ControlRequest, ControlSequence))
                            or len(steps) != 1
                            or self.vision_fallback is None
                            or stop.is_set()
                        ):
                            raise
                        remaining = missing.remaining or (step,)
                        if any(
                            not isinstance(r, ControlRequest)
                            or r.panel
                            or r.tab
                            or r.operation
                            not in {
                                "open the",
                                "switch to",
                                "select",
                                "choose",
                                "enable",
                                "disable",
                                "turn on",
                                "turn off",
                                "switch on",
                                "switch off",
                                "fill",
                            }
                            for r in remaining
                        ):
                            raise
                        command_tail = " then ".join(
                            f'fill {r.label} with "{r.value}"'
                            if r.operation == "fill"
                            else f"{r.operation} {r.label}"
                            for r in remaining
                        )
                        app_input = AppInput(
                            desktop,
                            remaining[0].app,
                            binding=(missing.root, missing.origin),
                        )
                        app_input.check()
                        self._publish(
                            run_id,
                            AgentState.GROUNDING,
                            "Checking this app’s navigation…",
                        )
                        self.vision_fallback.run_sync(
                            run_id,
                            command_tail,
                            target_hwnd=desktop.hwnd,
                            app_input=app_input,
                        )
                        return
                if not stop.is_set():
                    # Only the final action may supply an inverse. An optional
                    # first step can focus its target, but never modify it.
                    single_edit = len(steps) == 1 or (
                        len(steps) == 2
                        and getattr(steps[0], "action", None) in {"open", "switch"}
                    )
                    if (
                        self.stop is stop and single_edit
                        and isinstance(desktop.undo_record, (NoteUndo, WindowUndo))
                    ):
                        self.undo = desktop.undo_record
                    self._publish(run_id, AgentState.COMPLETED, result)
        except (DesktopError, AppLaunchError, VLMClientError) as exc:
            if (
                prepared is None
                and not started_execution
                and not isinstance(exc, (RejectedCommand, AppLaunchError))
                and self.vision_fallback is not None
                and not stop.is_set()
            ):
                enclave.vault.clear()
                self._publish(
                    run_id,
                    AgentState.GROUNDING,
                    "Switching to local vision…",
                )
                target_hwnd = getattr(self.window, "last_external_hwnd", None)
                try:
                    with self.input_lock:
                        ready = threading.Event()
                        self.release_focus.emit(run_id, ready)
                        if not ready.wait(4) or stop.is_set():
                            raise DesktopError("TaskDive couldn’t release focus.")
                        self.vision_fallback.run_sync(run_id, command, target_hwnd=target_hwnd)
                except Exception:
                    if not stop.is_set():
                        self._publish(run_id, AgentState.FAILED, "Couldn’t start local vision.")
                return
            if isinstance(exc, (DesktopError, AppLaunchError)):
                message = str(exc)
            elif isinstance(exc, (VLMTimeoutError, VLMUnavailableError)):
                message = "Local Vision model did not respond on port 8080. Run setup_laptop.py --check."
            else:
                message = (
                    "Qwen could not plan this request. Try one action and name the app."
                )
            if progress:
                message = f"{progress} · {message}"
            self._publish(run_id, AgentState.FAILED, message)
        except Exception as exc:
            # Commands, window titles and captured screen text stay off the bus.
            if type(exc).__name__ == "COMError":
                detail = "The application window was still loading. Please retry."
            else:
                detail = f"Windows action stopped ({type(exc).__name__})."
            self._publish(
                run_id,
                AgentState.FAILED,
                f"{progress} · {detail}" if progress else detail,
            )
        finally:
            enclave.vault.clear()
