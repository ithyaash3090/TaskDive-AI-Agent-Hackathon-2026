"""A keyboard-accessible approval surface inside the topmost Spotlight window."""

from PyQt5.QtCore import QEvent, Qt, pyqtSignal
from PyQt5.QtWidgets import (
    QBoxLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .approval import MAX_PAYLOAD, edit_error
from .styles import render_qss


class ApprovalPill(QFrame):
    drawerChanged = pyqtSignal()

    def __init__(self, hud):
        super().__init__(hud.card)
        self.session = hud.session
        self.review = None
        self.editing = False
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName("Review external action")
        self.setStyleSheet(
            render_qss("""
            QLabel#operation { font-size: 18px; font-weight: 600; }
            QLabel#warning { color: {{danger}}; }
            QLabel#note { color: {{muted}}; font-size: 13px; }
            QLabel#drawer { color: {{accent}}; font-weight: 600; }
            QLabel#shortcuts { color: {{muted}}; font-size: 12px; }
            QPlainTextEdit { background: {{canvas}}; border: 1px solid {{line}};
                border-radius: 9px; padding: 9px; }
            QPlainTextEdit:focus { border: 2px solid {{accent}}; }
            QPushButton { min-height: 24px; }
            QPushButton#abort { color: {{danger}}; background: {{danger-bg}}; }
            QPushButton#primary[external="true"]:enabled { background: {{commit}}; color: white; }
            QPushButton#primary[external="true"]:hover:enabled { background: {{ink}}; }
        """)
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.title = QLabel(objectName="operation")
        self.title.setTextFormat(Qt.PlainText)
        self.title.setWordWrap(True)
        layout.addWidget(self.title)
        heading = QHBoxLayout()
        self.drawer = QLabel("Edit masked message", objectName="drawer")
        self.counter = QLabel(objectName="note")
        heading.addWidget(self.drawer)
        heading.addStretch()
        heading.addWidget(self.counter)
        layout.addLayout(heading)
        self.body = QPlainTextEdit()
        self.body.setAccessibleName("Sanitized payload")
        self.body.setTabChangesFocus(True)
        self.body.textChanged.connect(self.validate_edit)
        layout.addWidget(self.body)
        self.warning = QLabel(objectName="warning")
        self.warning.setWordWrap(True)
        self.note = QLabel(
            "Keep the tokens in order. Edits need a fresh approval.", objectName="note"
        )
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        layout.addWidget(self.warning)
        self.buttons = QHBoxLayout()
        self.abort = QPushButton("Abort", objectName="abort")
        self.edit = QPushButton("Edit")
        self.accept = QPushButton("Approve", objectName="primary")
        self.abort.clicked.connect(self.session.interrupt)
        self.edit.clicked.connect(self.toggle_edit)
        self.accept.clicked.connect(self.commit)
        self.body.installEventFilter(self)
        self.buttons.addWidget(self.abort)
        self.buttons.addStretch()
        self.buttons.addWidget(self.edit)
        self.buttons.addWidget(self.accept)
        layout.addLayout(self.buttons)
        self.shortcuts = QLabel(objectName="shortcuts")
        self.shortcuts.setWordWrap(True)
        layout.addWidget(self.shortcuts)
        self.hide()

    def set_compact(self, compact):
        self.buttons.setDirection(
            QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight
        )

    def sync(self):
        pending = self.session.pending
        if pending is self.review:
            return
        self.review = pending
        self.editing = False
        self.warning.hide()
        self.body.clear()
        if pending is None:
            self.title.clear()
            self.hide()
            return
        self.title.setText(f"{pending.action.capitalize()}  →  {pending.destination}")
        self.edit.setVisible(bool(pending.payload))
        self.render_payload()
        self.show()
        self.setFocus()

    def render_payload(self):
        self.drawer.setVisible(self.editing)
        self.counter.setVisible(self.editing)
        self.warning.hide()
        self.note.setVisible(self.editing)
        self.body.setFixedHeight(128 if self.editing else 84)
        self.body.setReadOnly(not self.editing)
        self.body.setPlainText(self.review.payload or "No text payload")
        self.edit.setText("Discard edits" if self.editing else "Edit")
        self.accept.setText("Request review" if self.editing else "Approve")
        if self.editing:
            keys = "Ctrl+Enter requests review  ·  Esc aborts"
        else:
            keys = "Enter approves  ·  Esc aborts"
            if self.review.payload:
                keys += "  ·  E edits"
        self.shortcuts.setText(keys)
        self.accept.setProperty("external", not self.editing)
        self.accept.style().unpolish(self.accept)
        self.accept.style().polish(self.accept)
        self.accept.setEnabled(not self.editing)

    def validate_edit(self):
        if not self.editing:
            return
        proposed = self.body.toPlainText()
        self.counter.setText(f"{len(proposed)} / {MAX_PAYLOAD}")
        error = edit_error(self.review.payload, proposed)
        self.warning.setText(error)
        self.warning.setVisible(bool(error))
        self.note.setVisible(not error)
        self.accept.setEnabled(not error and proposed != self.review.payload)

    def toggle_edit(self):
        if not self.review or not self.review.payload:
            return
        self.editing = not self.editing
        self.render_payload()
        self.drawerChanged.emit()
        (self.body if self.editing else self).setFocus()

    def eventFilter(self, obj, event):
        if (
            obj is self.body
            and event.type() == QEvent.KeyPress
            and self.handle_key(event)
        ):
            return True
        return super().eventFilter(obj, event)

    def commit(self):
        if not self.review or not self.accept.isEnabled():
            return
        if self.editing:
            proposed = self.body.toPlainText()
            self.session.resolve(self.review.request_id, edited=proposed)
        else:
            self.session.resolve(self.review.request_id)

    def handle_key(self, event):
        if event.key() in (Qt.Key_Enter, Qt.Key_Return) and event.modifiers() in (
            Qt.ControlModifier,
            Qt.ControlModifier | Qt.KeypadModifier,
        ):
            if self.editing and not event.isAutoRepeat():
                self.commit()
            return True
        if event.key() == Qt.Key_Escape:
            if not event.isAutoRepeat():
                self.session.interrupt()
            return True
        if self.editing or event.modifiers() not in (Qt.NoModifier, Qt.KeypadModifier):
            return False
        if event.key() == Qt.Key_E:
            if not event.isAutoRepeat():
                self.toggle_edit()
            return True
        if event.key() in (Qt.Key_Enter, Qt.Key_Return):
            if not event.isAutoRepeat():
                if self.abort.hasFocus():
                    self.session.interrupt()
                elif self.edit.hasFocus():
                    self.toggle_edit()
                else:
                    self.commit()
            return True
        return False
