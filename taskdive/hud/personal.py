"""Private results and timed commands for the native command bar."""

import os
import re
import subprocess
import time
from datetime import datetime
from uuid import uuid4

from PyQt5.QtCore import QEvent, Qt, QTimer
from PyQt5.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from taskdive.agents.desktop_language import RejectedCommand
from taskdive.agents.personal import (
    Created,
    PersonalStore,
    ScheduledCommand,
    app_steps,
    app_or_file,
    command_text,
    local_action,
    shortcut_task,
    parse_schedule,
)
from taskdive.schedules import REVIEW
from .schedule import ScheduleSection
from .workflows import state_dir


class Results(QWidget):
    """Keep names, paths and private reminder text out of event bus history."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.title = QLabel()
        self.title.setTextFormat(Qt.PlainText)
        self.rows = QTreeWidget()
        self.rows.setRootIsDecorated(False)
        self.rows.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.rows.setColumnCount(2)
        self.rows.setHeaderHidden(True)
        self.rows.header().setStretchLastSection(False)
        self.rows.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.rows.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.rows.setFixedHeight(148)
        self.rows.setTextElideMode(Qt.ElideMiddle)
        self.action = QPushButton()
        self.action.clicked.connect(self.choose)
        self.edit = QPushButton("Edit")
        self.edit.clicked.connect(lambda: self.choose(edit=True))
        self.rows.itemActivated.connect(lambda *_: self.choose(edit=True))
        self.close_button = QPushButton("Done")
        self.close_button.clicked.connect(self.dismiss)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        bar = QHBoxLayout()
        bar.addWidget(self.title, 1)
        bar.addWidget(self.edit)
        bar.addWidget(self.action)
        bar.addWidget(self.close_button)
        layout.addLayout(bar)
        layout.addWidget(self.rows)
        window.layout_card.addWidget(self)
        window.installEventFilter(self)
        window.style_panel(
            self.rows,
            """
            QTreeWidget { background: {{surface}}; color: {{ink}};
                border: 1px solid {{line}}; border-radius: 8px; padding: 4px; }
            QTreeWidget::item { padding: 6px; }
            QTreeWidget::item:selected { background: {{tint}}; color: {{accent}}; }
        """,
        )
        self.hide()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Hide and not self.isHidden():
            self.dismiss()
        return False

    def display(self, title, rows, action, callback, *, edit=None):
        self.rows.clear()
        self.callback = callback
        self.on_edit = edit
        self.edit.setVisible(bool(rows) and edit is not None)
        self.close_button.setVisible(edit is None)
        self.action.setVisible(bool(rows) or edit is None)
        self.title.setText(title)
        self.action.setText(action)
        self.action.setEnabled(bool(rows))
        for name, detail, value in rows:
            item = QTreeWidgetItem([name, detail])
            item.setToolTip(0, name)
            item.setData(0, Qt.UserRole, value)
            self.rows.addTopLevelItem(item)
        self.rows.setVisible(bool(rows))
        self.rows.setFixedHeight(min(148, 18 + 34 * len(rows)) if edit else 148)
        self.rows.setCurrentItem(self.rows.topLevelItem(0))
        self.show()
        self.window.adjustSize()

    def choose(self, *, edit=False):
        item = self.rows.currentItem()
        if item and not self.window.session.active:
            try:
                callback = self.on_edit if edit and self.on_edit else self.callback
                callback(item.data(0, Qt.UserRole))
            except (OSError, RejectedCommand):
                self.title.setText("Item unavailable. Refresh the list.")

    def dismiss(self):
        self.hide()
        self.rows.clear()
        self.on_edit = None
        self.callback = None
        self.window.adjustSize()


class PersonalTools:
    def __init__(self, runner):
        self.runner = runner
        self.window = runner.window
        self.store = PersonalStore(state_dir() / "personal.sqlite3")
        self.section = ScheduleSection(self)
        self.panel = Results(self.window)
        for panel in (self.section, self.panel):
            for widget in (panel, *panel.findChildren(QWidget)):
                widget.installEventFilter(self.window)
        self.timer = QTimer(runner)
        self.timer.timeout.connect(self.tick)
        self.timer.start(1000)
        self.scheduled = None

    def tick(self):
        if self.window.session.active or self.runner.input_lock.locked():
            return
        try:
            now = time.time()
            expanded = self.section.toggle.isChecked()
            if expanded:
                busy = bool(self.section.text.text() or self.section.when.text())
            else:
                busy = self.panel.isVisible()
            busy = busy or bool(self.window.command.text())
            for job in self.store.jobs():
                key, due, task, launch, _ = job
                if due > now:
                    return
                if launch and busy:
                    continue
                break
            else:
                return
            notify = (
                self.window.tray is not None and self.window.tray.supportsMessages()
            )
            run = launch and now - due < 300
            if not run and not notify and busy:
                return
            run_id = uuid4().hex if run else None
            if not self.store.claim(job, now, run_id=run_id):
                return
            if self.runner.undo == Created("schedule", key):
                self.runner.undo = None
            if expanded:
                if self.section.editing == key:
                    self.section.reset()
                self.section.refresh()
            if run and launch == REVIEW:
                self.section.toggle.setChecked(False)
                self.window.command.setText(task)
                self.window.review_run_id = run_id
                self.window.present()
                self.window.trail.setText(
                    "Scheduled task · Review and press Enter to run"
                )
                return
            if run:
                self.scheduled = ScheduledCommand(task)
                try:
                    self.window.session.start("Scheduled task", run_id=run_id)
                finally:
                    self.scheduled = None
                return
            title = "Missed task" if launch else "TaskDive reminder"
            if launch:
                task = "Task was over five minutes late and did not run."
            if notify:
                self.window.tray.showMessage(
                    title, task, self.window.tray.Information, 15000
                )
            else:
                self.section.toggle.setChecked(False)
                self.panel.display(
                    title, [(task, "", None)], "Dismiss", lambda _: self.panel.dismiss()
                )
                self.window.present()
        except RejectedCommand:
            # A timer callback must not crash the Qt event loop on a locked database.
            return

    def show_shortcuts(self):
        rows = [
            (f"{name}  ·  {task}", "", name) for _, name, task in self.store.shortcuts()
        ]

        def run(name):
            self.window.command.setText("Run shortcut " + name)
            self.panel.dismiss()
            self.window.command.setFocus()

        self.panel.display(
            "Custom shortcuts" if rows else "No saved shortcuts", rows, "Load", run
        )

    def show_files(self, matches, limited):
        rows = [
            (
                str(path),
                datetime.fromtimestamp(stamp).strftime("%d %b %Y · %H:%M"),
                path,
            )
            for path, stamp in matches
        ]

        def reveal(path):
            if not path.is_file() or path.is_symlink():
                raise OSError
            subprocess.Popen(
                [
                    os.path.join(os.environ["SYSTEMROOT"], "explorer.exe"),
                    "/select,",
                    str(path),
                ]
            )

        title = "Files · newest first" if rows else "No matching files"
        if limited:
            title += " · partial results"
        self.panel.display(title, rows, "Show in folder", reveal)

    def prepare(self, command):
        """Return a status, a prevalidated plan, a file query, or None for normal routing."""
        self.section.toggle.setChecked(False)
        if not self.panel.isHidden():
            self.panel.dismiss()
        scheduled, self.scheduled = self.scheduled, None
        if scheduled:
            command = scheduled.text
        if re.match(r"^(?:can|could|may|should) i\b", command.strip(), re.I):
            return scheduled
        text = command_text(command)
        lower = text.casefold()
        if not text or len(text) > 800 or not text.isprintable():
            return scheduled
        action, args = local_action(text)
        if action == "upcoming":
            self.section.toggle.setChecked(True)
            return "Schedule · local time"
        if action == "shortcuts":
            self.show_shortcuts()
            return "Select a shortcut to load it"
        if action == "define":
            self.runner.undo = self.store.define(*args)
            return "Shortcut saved · say its name to run it"
        if scheduled:
            return scheduled
        if action == "cancel":
            self.store.remove(Created("schedule", args[0]))
            self.runner.undo = None
            return "Scheduled task cancelled"
        if action == "delete":
            if not self.store.query("DELETE FROM shortcuts WHERE name=?", args):
                raise RejectedCommand("No such shortcut. Try ‘list shortcuts’.")
            self.runner.undo = None
            return "Shortcut removed"
        if re.match(
            r"^(?:when i say|(?:create|add|save|define) (?:a )?shortcut)\b", lower
        ):
            raise RejectedCommand(
                "Try ‘When I say study mode, open Chrome and Notepad’."
            )
        if request := parse_schedule(
            text, datetime.now(), self.store.lookup, allow_review=True
        ):
            due, task, launch = request
            self.runner.undo = self.store.schedule(due, task, launch)
            if launch == REVIEW:
                return due.strftime("Review in Do Now on %d %b · %H:%M:%S")
            return ("Task" if launch else "Reminder") + due.strftime(
                " set for %d %b · %H:%M:%S"
            )
        if prepared := app_or_file(text):
            return prepared
        if action == "undo":
            if isinstance(self.runner.undo, Created):
                self.store.remove(self.runner.undo)
                self.runner.undo = None
                return "Undid the last creation"
            if self.runner.undo is None:
                raise RejectedCommand("The last task has no verified undo.")
            return [self.runner.undo]
        if task := shortcut_task(text, self.store.lookup):
            return app_steps(task)
        if lower.startswith("run shortcut "):
            raise RejectedCommand("No such shortcut. Try ‘list shortcuts’.")
        return None
