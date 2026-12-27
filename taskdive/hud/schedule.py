"""Inline scheduling controls for the live Spotlight dropdown."""

import time
from datetime import datetime
from math import ceil

from PyQt5.QtCore import QEvent, QPointF, Qt, QTimer
from PyQt5.QtGui import QColor, QPainter, QPen, QPolygonF
from PyQt5.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from taskdive.agents.desktop_language import RejectedCommand
from taskdive.agents.personal import (
    Created,
    schedule_task,
    schedule_time,
    schedule_when,
    split_schedule,
)
from taskdive.schedules import REVIEW, Recurrence

from .motion import CommandEdit


FREQUENCIES = {
    "": "Never",
    "hourly": "Every hour",
    "daily": "Daily",
    "weekdays": "Every weekday",
    "weekly": "Weekly",
    "monthly": "Monthly",
    "custom": "Custom",
}


def repeat_label(rule):
    if rule.repeat == "custom":
        return f"Every {rule.days} days" if rule.days > 1 else "Every day"
    return FREQUENCIES[rule.repeat]


def remaining_time(seconds):
    seconds = ceil(seconds)
    if seconds <= 0:
        return "Due now"
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    if days:
        return f"{days}d {hours}h left"
    if hours:
        return f"{hours}h {minutes:02}m left"
    if minutes:
        return f"{minutes}m {seconds:02}s left"
    return f"{seconds}s left"


class Heading(QPushButton):
    """Use the bar's current palette for the play, clock and disclosure icons."""

    def __init__(self, window, label, shortcut, *, toggle=False):
        super().__init__(label, window, objectName="section")
        self.bar = window
        self.setFixedHeight(28)
        self.setShortcut(shortcut)
        self.setToolTip(f"{label} ({shortcut})")
        self.setCheckable(toggle)
        self.installEventFilter(window)
        self.setCursor(Qt.PointingHandCursor)
        window.style_panel(
            self,
            """
            QPushButton#section { background: transparent; padding: 0 0 0 26px;
                font-size: 14px; font-weight: 600; text-align: left; }
            QPushButton#section:hover { background: {{surface}}; }
            QPushButton#section:focus { border-color: {{signal}}; }
        """,
        )

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        color = QColor(self.bar.colors["accent"])
        if not self.isCheckable():
            p.setPen(Qt.NoPen)
            p.setBrush(color)
            p.drawPolygon(QPolygonF([QPointF(7, 7), QPointF(18, 14), QPointF(7, 21)]))
            return
        p.setPen(QPen(color, 1.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        p.drawEllipse(QPointF(11, 14), 7, 7)
        p.drawPolyline(QPolygonF([QPointF(11, 10), QPointF(11, 14), QPointF(14, 16)]))
        p.translate(self.width() - 14, 14)
        if self.isChecked():
            p.rotate(180)
        p.drawPolyline(QPolygonF([QPointF(-5, -2), QPointF(0, 3), QPointF(5, -2)]))


class ScheduleSection(QWidget):
    def __init__(self, tools):
        bar = tools.window
        super().__init__(bar)
        self.tools = tools
        self.bar = bar
        self.editing = None
        self.draft = None
        self.countdown = QTimer(self)
        self.countdown.setInterval(1000)
        self.countdown.timeout.connect(self.update_remaining)
        self.now = Heading(bar, "Do Now", "Alt+N")
        self.now.clicked.connect(self.focus_now)
        bar.layout_card.insertWidget(1, self.now)
        divider = QFrame()
        divider.setFixedHeight(1)
        bar.style_panel(divider, "QFrame { background: {{line}}; }")
        bar.layout_card.addWidget(divider)
        self.toggle = Heading(bar, "Schedule for Later", "Alt+S", toggle=True)
        self.toggle.toggled.connect(self.expand)
        bar.layout_card.addWidget(self.toggle)
        bar.layout_card.addWidget(self)
        self.divider = divider
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        choices = QHBoxLayout()
        self.group = QButtonGroup(self)
        self.task = QPushButton("Task")
        self.reminder = QPushButton("Reminder")
        for button in (self.task, self.reminder):
            button.setCheckable(True)
            self.group.addButton(button)
            choices.addWidget(button)
            bar.style_panel(
                button,
                """
                QPushButton { padding: 4px 12px; font-size: 13px; }
                QPushButton:checked { color: {{accent}}; background: {{tint}}; }
                QPushButton:focus { border-color: {{signal}}; }
            """,
            )
        choices.addStretch()
        self.review = QCheckBox("Review in Do Now when due")
        self.review.setToolTip("Check the command and press Enter before each run.")
        choices.addWidget(self.review)
        self.discard = QPushButton("Discard edit")
        self.discard.clicked.connect(self.reset)
        choices.addWidget(self.discard)
        layout.addLayout(choices)
        self.text = CommandEdit()
        self.text.history = bar.task_history
        self.text.setClearButtonEnabled(True)
        self.text.setMaxLength(800)
        self.text.setAccessibleName("Task or reminder")
        self.text.returnPressed.connect(self.enter)
        layout.addWidget(self.text)
        time_row = QHBoxLayout()
        time_row.addWidget(QLabel("When"))
        self.when = CommandEdit()
        self.when.setClearButtonEnabled(True)
        self.when.setAccessibleName("When, local time")
        self.when.setMaxLength(60)
        self.when.setPlaceholderText("In 15 minutes, 6 PM or YYYY-MM-DD at 9 AM")
        self.when.setToolTip(
            "Use local time, for example tomorrow at 9 AM or in 30 minutes"
        )
        self.when.returnPressed.connect(self.save)
        for field in (self.text, self.when):
            field.setPalette(bar.command.palette())
            field.setInputMethodHints(Qt.ImhNoPredictiveText)
            bar.command_fields.append(field)
        time_row.addWidget(self.when, 1)
        layout.addLayout(time_row)
        repeat_row = QHBoxLayout()
        repeat_row.addWidget(QLabel("Repeat"))
        self.repeat = QComboBox()
        self.repeat.setAccessibleName("Repeat")
        for value, label in FREQUENCIES.items():
            self.repeat.addItem(label, value)
        repeat_row.addWidget(self.repeat, 1)
        self.days = QSpinBox()
        self.days.setAccessibleName("Repeat interval in days")
        self.days.setRange(1, 365)
        self.days.setPrefix("Every ")
        self.days.setSuffix(" days")
        repeat_row.addWidget(self.days)
        bar.style_panel(
            self,
            """
            QCheckBox { color: {{ink}}; font-size: 13px; }
            QCheckBox:focus { color: {{accent}}; }
            QComboBox, QSpinBox { color: {{ink}}; background: {{surface}};
                border: 1px solid {{control}}; border-radius: 7px; padding: 6px 10px; }
            QComboBox:focus, QSpinBox:focus { border-color: {{signal}}; }
            QComboBox QAbstractItemView { color: {{ink}}; background: {{surface}};
                selection-background-color: {{primary}}; selection-color: white; }
        """,
        )
        self.submit = QPushButton("Schedule", objectName="primary")
        self.submit.clicked.connect(self.save)
        repeat_row.addWidget(self.submit)
        layout.addLayout(repeat_row)
        self.repeat_hint = QLabel(objectName="hint")
        self.repeat_hint.setWordWrap(True)
        layout.addWidget(self.repeat_hint)
        self.feedback = QLabel(objectName="hint")
        self.feedback.setTextFormat(Qt.PlainText)
        self.feedback.setWordWrap(True)
        layout.addWidget(self.feedback)
        self.reminder.toggled.connect(self.select_history)
        self.reminder.toggled.connect(self.update_fields)
        self.review.toggled.connect(self.update_fields)
        self.text.textChanged.connect(self.update_fields)
        self.when.textChanged.connect(self.update_fields)
        self.repeat.currentIndexChanged.connect(self.update_fields)
        self.days.valueChanged.connect(self.update_fields)
        self.reset()
        self.hide()
        bar.installEventFilter(self)
        bar.session.changed.connect(self.sync)
        QWidget.setTabOrder(bar.action, self.toggle)
        QWidget.setTabOrder(self.toggle, self.task)

    def sync(self):
        active = self.bar.session.active
        for widget in (self.now, self.divider, self.toggle):
            widget.setVisible(not active)
        self.setEnabled(not active)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Hide:
            self.toggle.setChecked(False)
        if (
            event.type() == QEvent.KeyPress
            and event.key() == Qt.Key_Escape
            and self.toggle.isChecked()
            and not self.bar.session.active
        ):
            self.focus_now()
            return True
        return False

    def focus_now(self):
        self.toggle.setChecked(False)
        self.bar.command.setFocus()

    def expand(self, checked):
        self.setVisible(checked)
        if checked:
            self.refresh()
            self.text.setFocus()
        else:
            self.countdown.stop()
            self.tools.panel.dismiss()
            self.bar.command.setFocus()
        self.bar.fit_content()
        if checked and self.bar.isVisible():
            self.bar._place_on(self.bar.screen())

    def update_remaining(self):
        # Update only the time column. Keep selection, scroll and edits intact.
        rows = self.tools.panel.rows
        now = time.time()
        for index in range(rows.topLevelItemCount()):
            item = rows.topLevelItem(index)
            due = item.data(1, Qt.UserRole)
            if due is not None:
                stamp = datetime.fromtimestamp(due).strftime("%d %b %Y · %H:%M:%S")
                item.setText(1, f"{stamp}\n{remaining_time(due - now)}")

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            if self.editing is not None:
                self.reset()
            else:
                self.focus_now()
            return
        super().keyPressEvent(event)

    def select_history(self, reminder):
        self.text.history = (
            self.bar.reminder_history if reminder else self.bar.task_history
        )
        self.text.reset_cursor()

    def update_fields(self):
        reminder = self.reminder.isChecked()
        self.review.setVisible(not reminder)
        frequency = self.repeat.currentData()
        self.days.setVisible(frequency == "custom")
        self.days.setSuffix(" day" if self.days.value() == 1 else " days")
        self.repeat_hint.setVisible(bool(frequency))
        self.repeat_hint.setText(
            "Repeats until you cancel it in Upcoming."
            if reminder
            else "Press Enter in Do Now to run each occurrence."
            if self.review.isChecked()
            else "Named tasks run automatically, including sends. Foreground actions need review."
        )
        self.text.setPlaceholderText(
            "What should I remind you about?"
            if reminder
            else "Try “Play jazz on YouTube in 10 seconds”"
        )
        task = self.text.text().strip()
        self.submit.setEnabled(
            bool(task and (self.when.text().strip() or split_schedule(task)))
        )
        if not self.feedback.isHidden():
            self.feedback.hide()
        if self.isVisible():
            self.bar.adjustSize()

    def reset(self):
        self.editing = None
        self.original = None
        self.discard.hide()
        self.submit.setText("Schedule")
        self.task.setChecked(True)
        self.review.setChecked(False)
        self.text.clear()
        self.when.clear()
        self.repeat.setCurrentIndex(0)
        self.days.setValue(2)
        if self.draft is not None:
            reminder, text, when, repeat, days, review = self.draft
            self.draft = None
            (self.reminder if reminder else self.task).setChecked(True)
            self.text.setText(text)
            self.when.setText(when)
            self.repeat.setCurrentIndex(repeat)
            self.days.setValue(days)
            self.review.setChecked(review)
        self.update_fields()
        if self.isVisible():
            self.bar.adjustSize()

    def enter(self):
        if self.submit.isEnabled():
            self.save()
        else:
            self.when.setFocus()

    def message(self, text):
        self.feedback.setText(text)
        self.feedback.show()
        self.bar.adjustSize()

    def save(self):
        if self.bar.session.active or not self.submit.isEnabled():
            return
        try:
            task = self.text.text().strip()
            when = self.when.text().strip()
            if not when:
                task, when = split_schedule(task)
            when = schedule_when(when)
            prefix = (
                f"Remind me {when} to"
                if self.reminder.isChecked()
                else f"Schedule {when},"
            )
            command = f"{prefix} {task}"
            if not command.isprintable():
                raise RejectedCommand("Use a shorter, single-line task.")
            store = self.tools.store
            due = schedule_time(when, datetime.now())
            launch = False
            if not self.reminder.isChecked():
                task, launch = schedule_task(
                    task, store.lookup, review=self.review.isChecked()
                )
            rule = None
            frequency = self.repeat.currentData()
            if frequency:
                start = due
                if self.original:
                    previous_due, previous_rule = self.original
                    if (
                        frequency == previous_rule.repeat == "monthly"
                        and due == previous_due
                    ):
                        # Keep the original day of month across short months.
                        start = previous_rule.start
                rule = Recurrence(start=start, repeat=frequency, days=self.days.value())
                due = rule.next_at(due)
                if not due:
                    raise RejectedCommand("Choose an earlier start date.")
            self.tools.runner.undo = store.schedule(
                due, task, launch, replace_id=self.editing, recurrence=rule
            )
        except RejectedCommand as exc:
            self.message(str(exc))
            return
        self.text.remember(self.text.text().strip())
        self.when.remember(self.when.text().strip())
        if (
            not rule
            and launch != REVIEW
            and len(command.encode("utf-16-le")) <= 2 * self.bar.command.maxLength()
        ):
            self.bar.remember_command(command)
        keep_reminder = self.reminder.isChecked() and self.editing is None
        self.reset()
        if keep_reminder:
            self.reminder.setChecked(True)
        label = repeat_label(rule) + " · Next" if rule else "Scheduled for"
        if launch == REVIEW:
            label = "Review in Do Now · " + label
        self.message(label + due.strftime(" %d %b %Y at %H:%M:%S · local time"))
        self.refresh()
        self.text.setFocus()

    def refresh(self):
        self.countdown.stop()
        try:
            jobs = self.tools.store.jobs()
        except RejectedCommand as exc:
            self.tools.panel.dismiss()
            self.message(str(exc))
            return
        rows = []
        rules = {}
        for key, _, task, launch, raw in jobs:
            label = "Review" if launch == REVIEW else "Task" if launch else "Reminder"
            if raw:
                try:
                    rules[key] = Recurrence.model_validate_json(raw)
                    label += " · " + repeat_label(rules[key])
                except ValueError:
                    label += " · Invalid repeat"
            separator = "\n" if raw else " · "
            rows.append((f"#{key}  {label}{separator}{task}", "", key))

        def edit(key):
            _, due, task, launch, _ = next(job for job in jobs if job[0] == key)
            if self.editing is None:
                self.draft = (
                    self.reminder.isChecked(),
                    self.text.text(),
                    self.when.text(),
                    self.repeat.currentIndex(),
                    self.days.value(),
                    self.review.isChecked(),
                )
            self.editing = key
            (self.task if launch else self.reminder).setChecked(True)
            self.review.setChecked(launch == REVIEW)
            self.text.setText(task)
            rule = rules.get(key)
            self.original = (
                (datetime.fromtimestamp(due).replace(microsecond=0), rule)
                if rule
                else None
            )
            self.repeat.setCurrentIndex(
                self.repeat.findData(rule.repeat if rule else "")
            )
            self.days.setValue(rule.days if rule else 2)
            self.when.setText(
                datetime.fromtimestamp(due).strftime("%Y-%m-%d at %H:%M:%S")
            )
            self.discard.show()
            self.submit.setText("Save changes")
            self.feedback.hide()
            self.bar.adjustSize()
            self.when.setFocus()
            self.when.selectAll()

        def cancel(key):
            self.tools.store.remove(Created("schedule", key))
            self.tools.runner.undo = None
            if self.editing == key:
                self.reset()
            self.message(f"Cancelled #{key}")
            self.refresh()

        self.tools.panel.display(
            f"Upcoming ({len(rows)})" if rows else "No upcoming tasks or reminders",
            rows,
            "Cancel",
            cancel,
            edit=edit,
        )
        if jobs:
            tree = self.tools.panel.rows
            font = tree.font()
            font.setPixelSize(12)
            for index, (_, due, _, _, _) in enumerate(jobs):
                item = tree.topLevelItem(index)
                item.setData(1, Qt.UserRole, due)
                item.setTextAlignment(1, Qt.AlignRight | Qt.AlignVCenter)
                item.setFont(1, font)
            self.update_remaining()
            tree.setFixedHeight(14 + min(3, len(jobs)) * tree.sizeHintForRow(0))
            self.bar.adjustSize()
            self.countdown.start()
