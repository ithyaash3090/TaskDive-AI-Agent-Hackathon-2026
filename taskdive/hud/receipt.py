"""Synthetic invoice and mail controls for the standalone demo."""

from PyQt5.QtCore import QEvent, QPoint, Qt
from PyQt5.QtGui import QColor, QPainter
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout

from taskdive import BoundingBox, GroundSource, UIElementNode

from .styles import QSS_TOKENS, render_qss


class SampleReceipt(QFrame):
    def __init__(self, hud):
        super().__init__(
            hud, Qt.Tool | Qt.FramelessWindowHint | Qt.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setStyleSheet(
            render_qss("""
            QLabel#app { color: {{muted}}; font-size: 13px; font-weight: 600; }
            QLabel#invoice { color: {{ink}}; font-size: 19px; font-weight: 600; }
            QFrame#amount { background: white; border-radius: 6px; border: 1px solid {{line}}; }
            QFrame#amount QLabel { font-weight: 600; }
            QLabel#send { background: {{accent}}; color: white; font-weight: 600;
                padding: 10px; border-radius: 6px; }
        """)
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 24)
        self.app = QLabel(objectName="app")
        self.title = QLabel(objectName="invoice")
        layout.addWidget(self.app)
        layout.addWidget(self.title)
        layout.addSpacing(40)
        self.amount = QFrame(objectName="amount")
        row = QHBoxLayout(self.amount)
        row.setContentsMargins(12, 12, 12, 12)
        row.addWidget(QLabel("Balance due"))
        row.addStretch()
        row.addWidget(QLabel("$1,240.00"))
        layout.addWidget(self.amount)
        self.send = QLabel("Send", objectName="send")
        self.send.setAlignment(Qt.AlignCenter)
        layout.addWidget(self.send)
        self.send.hide()
        self.setFixedWidth(370)
        self.adjustSize()
        hud.compare.toggled.connect(self.hide)
        hud.installEventFilter(self)

    def eventFilter(self, obj, event):
        if obj is self.parentWidget():
            if event.type() == QEvent.Hide:
                self.hide()
            elif (
                event.type() == QEvent.Show
                and obj.session.pending
                and not self.send.isHidden()
            ):
                self.show()
        return super().eventFilter(obj, event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(QSS_TOKENS["canvas"]))
        painter.setPen(QColor(QSS_TOKENS["control"]))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 14, 14)

    def target(self, *, sending=False):
        hud = self.parentWidget()
        if not hud.isVisible() and not sending:
            return None
        self.app.setText(
            "Mail    /    Sample draft"
            if sending
            else "PDF viewer    /    Sample document"
        )
        self.title.setText(
            "To  ·  [EMAIL_1]" if sending else "Invoice  ·  [INVOICE_ID_1]"
        )
        self.send.setVisible(sending)
        self.amount.setVisible(not sending)
        self.layout().activate()
        self.adjustSize()
        y = hud.geometry().bottom() + 8
        if sending:
            y = hud.screen().availableGeometry().bottom() - self.height() - 24
        self.move(hud.geometry().center().x() - self.width() // 2, y)
        self.show()
        control = self.send if sending else self.amount
        pos = control.mapToGlobal(QPoint(0, 0))
        screen = self.windowHandle().screen()
        origin = screen.geometry().topLeft()
        scale = screen.devicePixelRatio()
        top_left = origin + (pos - origin) * scale
        if top_left.x() < 0 or top_left.y() < 0:
            self.hide()
            return None
        return UIElementNode(
            element_id="demo-send" if sending else "sample-balance",
            name="Mail / Send" if sending else "Balance due",
            source=GroundSource.UIA_FAST_PATH if sending else GroundSource.VLM_ROI_CROP,
            confidence=0.98 if sending else 0.96,
            bounds=BoundingBox(
                x=top_left.x(),
                y=top_left.y(),
                width=round(control.width() * scale),
                height=round(control.height() * scale),
            ),
        )
