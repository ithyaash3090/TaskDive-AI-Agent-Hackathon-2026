"""Private results and timed commands for the native command bar."""

import os
import re
import subprocess
import time
from datetime import datetime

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

from taskdive.agents.desktop_language import POLITE, RejectedCommand
from taskdive.agents.personal import (
    Created,
    PersonalStore,
    app_steps,
    file_query,
    parse_schedule,
)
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
        self.rows.itemActivated.connect(lambda *_: self.choose())
        close = QPushButton("Done")
        close.clicked.connect(self.dismiss)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        bar = QHBoxLayout()
        bar.addWidget(self.title, 1)
        bar.addWidget(self.action)
        bar.addWidget(close)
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

    def display(self, title, rows, action, callback):
        self.rows.clear()
        self.callback = callback
        self.title.setText(title)
        self.action.setText(action)
        self.action.setEnabled(bool(rows))
        for name, detail, value in rows:
            item = QTreeWidgetItem([name, detail])
            item.setToolTip(0, name)
            item.setData(0, Qt.UserRole, value)
            self.rows.addTopLevelItem(item)
        self.rows.setVisible(bool(rows))
        self.rows.setCurrentItem(self.rows.topLevelItem(0))
        self.show()
        self.window.adjustSize()

    def choose(self):
        item = self.rows.currentItem()
        if item and not self.window.session.active:
            try:
                self.callback(item.data(0, Qt.UserRole))
            except (OSError, RejectedCommand):
                self.title.setText("Item unavailable. Refresh the list.")

    def dismiss(self):
        self.hide()
        self.rows.clear()
        self.window.adjustSize()


class PersonalTools:
    def __init__(self, runner):
        self.runner = runner
        self.window = runner.window
        self.store = PersonalStore(state_dir() / "personal.sqlite3")
        self.panel = Results(self.window)
        self.timer = QTimer(runner)
        self.timer.timeout.connect(self.tick)
        self.timer.start(2000)
        self.scheduled = None

    def tick(self):
        if self.window.session.active or self.runner.input_lock.locked():
            return
        try:
            now = time.time()
            for key, due, task, launch in self.store.pending():
                if due > now:
                    return
                if launch and (self.window.command.text() or self.panel.isVisible()):
                    continue
                break
            else:
                return
            notify = (
                self.window.tray is not None and self.window.tray.supportsMessages()
            )
            run = launch and now - due < 300
            if (
                not run
                and not notify
                and (self.window.command.text() or self.panel.isVisible())
            ):
                return
            self.store.remove(Created("schedule", key))
            if self.runner.undo == Created("schedule", key):
                self.runner.undo = None
            if run:
                self.scheduled = app_steps(task)
                try:
                    self.window.session.start("Scheduled app launch")
                finally:
                    self.scheduled = None
                return
            title = "Missed app launch" if launch else "TaskDive reminder"
            if notify:
                self.window.tray.showMessage(
                    title, task, self.window.tray.Information, 15000
                )
            else:
                self.panel.display(
                    title, [(task, "", None)], "Dismiss", lambda _: self.panel.dismiss()
                )
                self.window.present()
        except RejectedCommand:
            # A timer callback must not crash the Qt event loop on a locked database.
            return

    def show_schedule(self):
        rows = [
            (
                f"#{key}  {'Launch' if launch else 'Remind'} · {task}",
                datetime.fromtimestamp(due).strftime("%d %b %Y · %H:%M:%S"),
                key,
            )
            for key, due, task, launch in self.store.pending()
        ]

        def cancel(key):
            self.store.remove(Created("schedule", key))
            self.runner.undo = None
            self.show_schedule()

        self.panel.display(
            "Scheduled tasks" if rows else "No pending tasks",
            rows,
            "Cancel task",
            cancel,
        )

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
        if not self.panel.isHidden():
            self.panel.dismiss()
        if self.scheduled is not None:
            steps, self.scheduled = self.scheduled, None
            return steps
        if re.match(r"^(?:can|could|may|should) i\b", command.strip(), re.I):
            return None
        text = POLITE.sub("", command.strip()).rstrip(".!?")
        lower = text.casefold()
        if not text or len(text) > 800 or not text.isprintable():
            return None
        if re.fullmatch(
            r"(?:show|list|view) (?:my )?(?:reminders|scheduled tasks|schedule)", lower
        ):
            self.show_schedule()
            return "Schedule · local time"
        if re.fullmatch(r"(?:show|list|view) (?:my )?(?:custom )?shortcuts", lower):
            self.show_shortcuts()
            return "Select a shortcut to load it"
        if m := re.fullmatch(
            r"(?:cancel|delete|remove) (?:reminder|scheduled task|task) #?(\d{1,9})",
            lower,
        ):
            self.store.remove(Created("schedule", int(m[1])))
            self.runner.undo = None
            return "Scheduled task cancelled"
        if m := re.fullmatch(r"(?:delete|remove|forget) shortcut (.+)", lower):
            if not self.store.query("DELETE FROM shortcuts WHERE name=?", (m[1],)):
                raise RejectedCommand("No such shortcut. Try ‘list shortcuts’.")
            self.runner.undo = None
            return "Shortcut removed"
        if m := re.fullmatch(
            r"(?:(?:create|add|save|define) (?:a )?shortcut (?:called )?|when i say )"
            r"(.+?)(?:\s*[:,=]\s*| (?:to|for|as) | (?=open ))(.+)",
            text,
            re.I,
        ):
            self.runner.undo = self.store.define(m[1].strip('"“”'), m[2])
            return "Shortcut saved · say its name to run it"
        if re.match(
            r"^(?:when i say|(?:create|add|save|define) (?:a )?shortcut)\b", lower
        ):
            raise RejectedCommand(
                "Try ‘When I say study mode, open Chrome and Notepad’."
            )
        if request := parse_schedule(text, datetime.now(), self.store.lookup):
            due, task, launch = request
            self.runner.undo = self.store.schedule(due, task, launch)
            return ("App launch" if launch else "Reminder") + due.strftime(
                " set for %d %b · %H:%M:%S"
            )
        if query := file_query(text, datetime.now()):
            return query
        if re.fullmatch(
            r"undo (?:that|what you just did|(?:my |the )?(?:last|previous) (?:task|action|command|step))",
            lower,
        ):
            if isinstance(self.runner.undo, Created):
                self.store.remove(self.runner.undo)
                self.runner.undo = None
                return "Undid the last creation"
            if self.runner.undo is None:
                raise RejectedCommand("The last task has no verified undo.")
            return [self.runner.undo]
        name = re.sub(r"^(?:run shortcut|activate|run) ", "", lower)
        if task := self.store.lookup(name):
            return app_steps(task)
        if lower.startswith("run shortcut "):
            raise RejectedCommand("No such shortcut. Try ‘list shortcuts’.")
        return None
