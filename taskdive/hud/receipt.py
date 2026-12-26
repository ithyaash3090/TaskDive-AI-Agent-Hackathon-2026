"""A synthetic invoice surface used only by the standalone demo."""

from PyQt5.QtCore import QPoint, Qt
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
        """)
        )
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 24)
        layout.addWidget(QLabel("PDF viewer    /    Sample document", objectName="app"))
        layout.addWidget(QLabel("Invoice  ·  [INVOICE_ID_1]", objectName="invoice"))
        layout.addSpacing(40)
        self.amount = QFrame(objectName="amount")
        row = QHBoxLayout(self.amount)
        row.setContentsMargins(12, 12, 12, 12)
        row.addWidget(QLabel("Balance due"))
        row.addStretch()
        row.addWidget(QLabel("$1,240.00"))
        layout.addWidget(self.amount)
        self.setFixedWidth(370)
        self.adjustSize()
        hud.compare.toggled.connect(self.hide)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setBrush(QColor(QSS_TOKENS["canvas"]))
        painter.setPen(QColor(QSS_TOKENS["control"]))
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 14, 14)

    def target(self):
        hud = self.parentWidget()
        if not hud.isVisible():
            return None
        self.move(
            hud.geometry().center().x() - self.width() // 2, hud.geometry().bottom() + 8
        )
        self.show()
        pos = self.amount.mapToGlobal(QPoint(0, 0))
        screen = self.windowHandle().screen()
        origin = screen.geometry().topLeft()
        scale = screen.devicePixelRatio()
        top_left = origin + (pos - origin) * scale
        if top_left.x() < 0 or top_left.y() < 0:
            self.hide()
            return None
        return UIElementNode(
            element_id="sample-balance",
            source=GroundSource.VLM_ROI_CROP,
            confidence=0.96,
            bounds=BoundingBox(
                x=top_left.x(),
                y=top_left.y(),
                width=round(self.amount.width() * scale),
                height=round(self.amount.height() * scale),
            ),
        )
