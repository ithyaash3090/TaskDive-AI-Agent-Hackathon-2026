"""Local, per-installation link between the workflow page and the Qt command bar."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import sys
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from PyQt5.QtCore import QObject, QTimer
from PyQt5.QtNetwork import QLocalServer, QLocalSocket

from taskdive.agents.camera import photo_requested
from taskdive.memory.store import AuditRunRecord, TaskDiveMemoryStore

from .session import FINISHED


def state_dir() -> Path:
    return Path(os.environ.get("TASKDIVE_STATE_DIR", ".taskdive")).resolve()


def channel(directory: Path) -> str:
    key = os.path.normcase(str(directory.resolve()))
    return f"TaskDive-{uuid5(NAMESPACE_URL, key).hex}"


def request_spotlight(directory: Path, command: str | None = None) -> dict:
    """Read status or present a draft. The web process cannot press Start or approve."""
    client = QLocalSocket()
    try:
        client.connectToServer(channel(directory))
        if not client.waitForConnected(350):
            return {"connected": False}
        client.write(json.dumps({"command": command}).encode() + b"\n")
        client.flush()
        if not client.canReadLine() and not client.waitForReadyRead(1200):
            return {"connected": False}
        return json.loads(bytes(client.readLine(4096)))
    except (ValueError, OSError):
        return {"connected": False}
    finally:
        client.abort()


def open_workflows():
    """The updater may have loaded the HUD from an isolated runtime directory."""
    root = state_dir().parent
    subprocess.Popen(
        [sys.executable, "-m", "web", "--open"],
        cwd=root,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def task_title(command: str) -> str:
    """Only use fixed labels. Literal text, expressions and targets stay in TaskDive."""
    text = command.casefold()
    if photo_requested(text.rstrip(" .!?")):
        return "Take a photo in Camera"
    if re.search(r"\b(type|write|jot down)\b", text) and "notepad" in text:
        return "Write in Notepad"
    if re.search(r"\b(left|right|snap|tile|maximize|minimize|restore)\b", text):
        return "Arrange windows"
    if re.search(r"\b(note ?pad|text editor)\b", text):
        return "Notepad task"
    if re.search(r"\b(calculator|calculate|compute)\b", text):
        return "Calculator task"
    if re.match(r"^(remind me|set (a )?reminder)\b", text):
        return "Set a reminder"
    if text.startswith("schedule "):
        return "Schedule a desktop task"
    for app in ("WhatsApp", "Gmail", "YouTube", "Spotify", "File Explorer", "Paint",
                "Chrome", "Edge", "Firefox", "Excel", "PowerPoint", "Clock", "Settings", "Word", "Visual Studio Code"):
        if re.search(r"\b" + re.escape(app.casefold()) + r"\b", text):
            if re.match(r"^(open|launch|start) ", text) and text.endswith(app.casefold()):
                return "Open " + app
            return app + " task"
    return "Desktop task"


class WorkflowLink(QObject):
    """Serve bounded requests on Qt's GUI thread and retain safe run summaries."""

    def __init__(self, window, directory: Path):
        super().__init__(window)
        self.window = window
        self.store = TaskDiveMemoryStore(directory / "taskdive.sqlite3")
        self.current = None
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self._accept)
        self.server.listen(channel(directory))
        window.session.commandRequested.connect(self._start)
        window.session.changed.connect(self._update)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._scheduled)
        if self.server.isListening():
            self.timer.start(10000)

    def _scheduled(self):
        if self.window.session.active or self.window.command.text() or self.window.isVisible():
            return
        with suppress(sqlite3.Error):
            draft = self.store.claim_draft(datetime.now(), with_id=True)
            if draft:
                self._handle(draft[1])
                self.window.draft_event = draft[0]

    def close(self):
        self.timer.stop()
        self.server.close()
        self.store.close()

    def _start(self, run_id, command):
        draft = self.window.session.draft_event
        if draft:
            with suppress(sqlite3.Error):
                self.store.link_draft(draft, run_id)
        self.current = AuditRunRecord(
            run_id=run_id,
            command=task_title(command),
            status=self.window.session.state.value,
            metadata={"source": "spotlight"},
        )

    def _update(self):
        session = self.window.session
        if self.current is None or self.current.run_id != session.run_id:
            return
        self.current.status = session.state.value
        if self.current.status == "FAILED":
            # Keep only bounded step numbers. Details may contain document
            # names or other private data that must not enter the audit log.
            step = re.match(r"Step ([0-9]{1,3}) of ([0-9]{1,3})\b", session.detail)
            if step:
                self.current.metadata.update(failed_step=int(step[1]), step_count=int(step[2]))
        if session.state in FINISHED:
            # A vision run writes its own detailed record. Never overwrite it.
            with suppress(sqlite3.Error):
                self.store.record_run(self.current, only_if_new=True)
            self.current = None

    def _accept(self):
        socket = self.server.nextPendingConnection()
        socket.setReadBufferSize(12000)
        socket.disconnected.connect(socket.deleteLater)
        timeout = QTimer(socket)
        timeout.setSingleShot(True)
        timeout.timeout.connect(socket.abort)
        timeout.start(2000)

        def reply():
            if not socket.canReadLine():
                return
            try:
                message = json.loads(bytes(socket.readLine()))
                response = self._handle(message["command"])
            except (ValueError, TypeError, KeyError):
                socket.abort()
                return
            socket.write(json.dumps(response).encode() + b"\n")
            socket.disconnectFromServer()

        socket.readyRead.connect(reply)
        reply()

    def _handle(self, command):
        window = self.window
        result = {
            "connected": True,
            "shortcut": bool(window.hotkey.hwnd),
            "busy": window.session.active,
            "draft": bool(window.command.text()),
            "limit": window.command.maxLength(),
            "active": self.current.model_dump() if self.current else None,
        }
        if command is None:
            return result
        if not isinstance(command, str) or not command.isprintable():
            raise ValueError("Invalid draft")
        if len(command.encode("utf-16-le")) // 2 > result["limit"]:
            result["error"] = "This task is too long for TaskDive."
        elif result["busy"] and not window.session.pending:
            result["error"] = (
                "TaskDive is working. Wait for it to finish or press Esc to stop."
            )
        elif command and (result["busy"] or result["draft"]):
            result["error"] = "Finish or clear the current task in TaskDive first."
        else:
            if command:
                window.command.setText(command)
            window.present()
        return result
