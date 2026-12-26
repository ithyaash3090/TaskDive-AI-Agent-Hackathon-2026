"""Bridge the native Spotlight session to local inference and Windows input."""

from __future__ import annotations

import threading

from PyQt5.QtCore import QObject, Qt, QTimer, pyqtSignal

from taskdive import AgentState, EventTopic, ExecutionEvent
from taskdive.agents.desktop_plan import (
    NLP_CONFIG,
    DesktopError,
    compile_command,
    start_language_server,
)
from taskdive.agents.windows_desktop import WindowsDesktop
from taskdive.enclave import PIIEnclave
from taskdive.graph.vlm_client import LlamaServerClient, VLMClientError


class DesktopRunner(QObject):
    release_focus = pyqtSignal(str, object)

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.session = window.session
        self.bus = self.session.bus
        self.stop = threading.Event()
        self.input_lock = threading.Lock()
        self.session.commandRequested.connect(self.start)
        self.session.changed.connect(self._state_changed)
        self.release_focus.connect(self._hide, Qt.QueuedConnection)
        self.window.mode.setText("Local desktop")

    def start(self, run_id, command):
        self.stop = threading.Event()
        threading.Thread(
            target=self._run, args=(run_id, command, self.stop), daemon=True
        ).start()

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

    def _run(self, run_id, command, stop):
        enclave = PIIEnclave()
        try:
            import uiautomation as auto

            self._publish(run_id, AgentState.GROUNDING, "Interpreting with Qwen 3B…")
            start_language_server()
            if stop.is_set():
                return
            with LlamaServerClient(NLP_CONFIG) as client:
                plan = compile_command(command, client, enclave)
            if stop.is_set():
                return
            with self.input_lock, auto.UIAutomationInitializerInThread():
                if stop.is_set():
                    return
                ready = threading.Event()
                self.release_focus.emit(run_id, ready)
                if not ready.wait(4) or stop.is_set():
                    raise DesktopError("Spotlight couldn’t release focus.")
                desktop = WindowsDesktop(auto, stop, enclave)
                for index, step in enumerate(plan.steps, 1):
                    if stop.is_set():
                        return
                    self._publish(
                        run_id,
                        AgentState.EXECUTING,
                        f"Step {index} of {len(plan.steps)}",
                    )
                    result = desktop.perform(step)
                if not stop.is_set():
                    self._publish(run_id, AgentState.COMPLETED, result)
        except DesktopError as exc:
            self._publish(run_id, AgentState.FAILED, str(exc))
        except VLMClientError:
            self._publish(
                run_id,
                AgentState.FAILED,
                "Local model unavailable or invalid plan. Retry.",
            )
        except Exception as exc:
            # Commands, window titles and captured screen text stay off the bus.
            self._publish(
                run_id,
                AgentState.FAILED,
                f"Windows action stopped ({type(exc).__name__}).",
            )
        finally:
            enclave.vault.clear()
