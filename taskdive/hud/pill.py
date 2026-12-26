"""A keyboard-accessible approval surface inside the topmost Spotlight window."""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from .approval import edit_error
from .styles import render_qss


class ApprovalPill(QFrame):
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
            QPlainTextEdit { background: {{canvas}}; border: 1px solid {{line}};
                border-radius: 9px; padding: 9px; }
            QPlainTextEdit:focus { border: 2px solid {{accent}}; }
            QPushButton { min-height: 24px; }
            QPushButton#abort { color: {{danger}}; background: {{danger-bg}}; }
        """)
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        self.title = QLabel(objectName="operation")
        self.title.setTextFormat(Qt.PlainText)
        self.title.setWordWrap(True)
        layout.addWidget(self.title)
        self.body = QPlainTextEdit()
        self.body.setAccessibleName("Sanitized payload")
        self.body.setTabChangesFocus(True)
        self.body.setFixedHeight(84)
        layout.addWidget(self.body)
        self.warning = QLabel(objectName="warning")
        layout.addWidget(self.warning)
        buttons = QHBoxLayout()
        self.abort = QPushButton("Abort    Esc", objectName="abort")
        self.edit = QPushButton("Edit    E")
        self.accept = QPushButton("Approve    Enter", objectName="primary")
        self.abort.clicked.connect(self.session.interrupt)
        self.edit.clicked.connect(self.toggle_edit)
        self.accept.clicked.connect(self.commit)
        buttons.addWidget(self.abort)
        buttons.addStretch()
        buttons.addWidget(self.edit)
        buttons.addWidget(self.accept)
        layout.addLayout(buttons)
        self.hide()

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
        self.body.setPlainText(pending.payload or "No text payload")
        self.body.setReadOnly(True)
        self.edit.setVisible(bool(pending.payload))
        self.edit.setText("Edit    E")
        self.accept.setText("Approve    Enter")
        self.show()
        self.setFocus()

    def toggle_edit(self):
        if not self.review or not self.review.payload:
            return
        self.editing = not self.editing
        self.warning.hide()
        self.body.setReadOnly(not self.editing)
        self.body.setPlainText(self.review.payload)
        self.edit.setText("Discard edits" if self.editing else "Edit    E")
        self.accept.setText("Request review" if self.editing else "Approve    Enter")
        (self.body if self.editing else self).setFocus()

    def commit(self):
        if not self.review:
            return
        if self.editing:
            proposed = self.body.toPlainText()
            error = edit_error(self.review.payload, proposed)
            if error:
                self.warning.setText(error)
                self.warning.show()
                self.body.setFocus()
                return
            self.session.resolve(self.review.request_id, edited=proposed)
        else:
            self.session.resolve(self.review.request_id)

    def handle_key(self, event):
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
