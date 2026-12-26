"""Side-by-side local inspection. Never send frame buffers through bus history."""

from PyQt5.QtCore import Qt, QTimer, QSize, pyqtSlot
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPixmap
from PyQt5.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from taskdive.schemas import BoundingBox, MaskedFrame

from .examples import SAMPLES
from .styles import QSS_TOKENS, render_qss


def from_bgr(image_bgr) -> QImage:
    """Take an owned snapshot of a CapturedFrame or ROI's BGR byte array."""
    import numpy as np

    if image_bgr.ndim != 3 or image_bgr.shape[2] != 3 or image_bgr.dtype != np.uint8:
        raise ValueError("Expected a three-channel uint8 BGR frame")
    array = np.ascontiguousarray(image_bgr)
    h, w = array.shape[:2]
    if not h or not w:
        raise ValueError("Empty BGR frame")
    return QImage(array.data, w, h, array.strides[0], QImage.Format_BGR888).copy()


def sample_pair(record):
    """Run the offline enclave on a synthetic document with known word locations."""
    import numpy as np

    from taskdive.enclave import OCRWord, PIIEnclave

    image = QImage(620, 314, QImage.Format_RGB32)
    image.fill(QColor(QSS_TOKENS["surface"]))
    p = QPainter(image)
    p.setRenderHint(QPainter.Antialiasing)
    p.fillRect(0, 0, 620, 68, QColor(QSS_TOKENS["inset"]))
    p.setPen(QColor(QSS_TOKENS["ink"]))
    font = QFont("Segoe UI")
    font.setPixelSize(26)
    font.setBold(True)
    p.setFont(font)
    p.drawText(26, 45, "Invoice summary")
    fields = [
        ("Reference", record["invoice"]),
        ("Recipient", record["email"]),
        ("Amount", record["amount"]),
    ]
    font.setBold(False)
    font.setPixelSize(24)
    p.setFont(font)
    words = []
    for i, (label, original) in enumerate(fields):
        y = 122 + i * 74
        p.setPen(QColor(QSS_TOKENS["muted"]))
        p.drawText(26, y, label)
        p.setPen(QColor(QSS_TOKENS["ink"]))
        p.drawText(202, y, original)
        words.append(
            OCRWord(original, BoundingBox(x=189, y=y - 35, width=404, height=52))
        )
    p.end()
    bgr = image.convertToFormat(QImage.Format_BGR888)
    buffer = bgr.constBits().asstring(bgr.sizeInBytes())
    pixels = np.frombuffer(buffer, dtype=np.uint8).reshape(
        bgr.height(), bgr.bytesPerLine()
    )
    pixels = pixels[:, : bgr.width() * 3].reshape(bgr.height(), bgr.width(), 3)
    enclave = PIIEnclave()
    try:
        redacted, metadata = enclave.process_frame(pixels, ocr_words=words)
        output = from_bgr(redacted)
        # Re-label the opaque regions at a legible size for a small thumbnail.
        painter = QPainter(output)
        painter.setFont(font)
        painter.setPen(Qt.white)
        for span in metadata.spans:
            painter.fillRect(*span.bounds.as_tuple(), QColor(QSS_TOKENS["ink"]))
            painter.drawText(span.bounds.x + 13, span.bounds.y + 35, span.token)
        painter.end()
        return image, output, metadata
    finally:
        enclave.vault.clear()


class FramePreview(QFrame):
    """Accept matched QImages on the GUI thread, retaining only displayed thumbnails."""

    def __init__(self, hud):
        super().__init__(hud.card)
        self.session = hud.session
        self.demo = hud.demo
        self.index = 0
        self.setStyleSheet(
            render_qss("""
            QLabel[panel="true"] { background: {{canvas}}; border-radius: 9px;
                border: 1px solid {{line}}; color: {{muted}}; }
            QLabel#meta { color: {{muted}}; font-size: 13px; }
            QPushButton { padding: 5px 10px; font-size: 13px; }
        """)
        )
        box = QVBoxLayout(self)
        box.setContentsMargins(0, 0, 0, 0)
        views = QHBoxLayout()
        self.raw = self._pane(views, "Raw frame")
        self.masked = self._pane(views, "Token-masked frame")
        box.addLayout(views)
        actions = QHBoxLayout()
        self.meta = QLabel(objectName="meta")
        actions.addWidget(self.meta, 1)
        self.control = QPushButton("Pause" if self.demo else "Hold to reveal")
        actions.addWidget(self.control)
        box.addLayout(actions)
        self.timer = QTimer(self)
        self.timeout = QTimer(self)
        self.timeout.setSingleShot(True)
        self.timeout.timeout.connect(self.clear)
        if self.demo:
            self.control.clicked.connect(self.toggle_playback)
            self.timer.setInterval(3000)
            self.timer.timeout.connect(self.next_sample)
        else:
            self.control.pressed.connect(self.request_raw)
            self.control.released.connect(self.conceal)
            self.timer.setSingleShot(True)
            self.timer.timeout.connect(self.conceal)
            self.session.changed.connect(self.check_session)
        self.clear()
        self.hide()

    def _pane(self, views, title):
        column = QVBoxLayout()
        column.addWidget(QLabel(title))
        pane = QLabel(alignment=Qt.AlignCenter)
        pane.setProperty("panel", True)
        pane.setAccessibleName(title)
        pane.setFixedHeight(162)
        pane.setMinimumWidth(1)
        column.addWidget(pane)
        views.addLayout(column, 1)
        return pane

    def _draw(self, pane, image):
        thumb = image.scaled(
            QSize(max(1, pane.width() - 4), pane.height() - 4),
            Qt.KeepAspectRatio,
            Qt.SmoothTransformation,
        )
        pane.setPixmap(QPixmap.fromImage(thumb))

    def clear(self):
        self.conceal()
        self.timeout.stop()
        self.masked.setText("Waiting for a frame")
        self.meta.setText("No frame displayed")

    def check_session(self):
        if not self.session.active:
            self.clear()

    def request_raw(self):
        if self.session.active:
            self.raw.setText("Waiting for next frame")
            self.timer.start(6000)

    def conceal(self):
        self.timer.stop()
        self.raw.setText("Hidden")

    def accepting(self, run_id):
        return (
            not self.demo
            and self.isVisible()
            and self.session.active
            and self.session.run_id == run_id
        )

    def revealing(self):
        return (
            self.timer.isActive()
            and self.control.isDown()
            and self.window().isActiveWindow()
        )

    @pyqtSlot(str, object, object, object)
    def display_enclave_frame(self, run_id, masked_bgr, metadata, vault):
        """Bind the vault lookup to the specific masked frame, only while revealing."""
        if not self.accepting(run_id):
            return
        try:
            masked = from_bgr(masked_bgr)
            raw = None
            if self.revealing() and metadata.has_raw_in_vault:
                pixels = vault.get_raw_frame(metadata.frame_id)
                if pixels is not None:
                    raw = from_bgr(pixels)
        except (ValueError, TypeError, AttributeError):
            self.clear()
            return
        self.display_pair(run_id, metadata, masked, raw)

    @pyqtSlot(str, object, object, object)
    def display_pair(self, run_id, metadata, masked, raw=None):
        """Pass the enclave's masked output first. Never substitute raw for missing data."""
        if not self.accepting(run_id):
            return
        if (
            not isinstance(metadata, MaskedFrame)
            or not isinstance(masked, QImage)
            or masked.isNull()
            or (masked.width(), masked.height()) != (metadata.width, metadata.height)
            or (
                raw is not None
                and (not isinstance(raw, QImage) or raw.size() != masked.size())
            )
        ):
            self.clear()
            self.meta.setText("Frame unavailable · Check input dimensions")
            return
        self._draw(self.masked, masked)
        if metadata.has_raw_in_vault and raw is not None and self.revealing():
            self._draw(self.raw, raw)
        else:
            self.raw.setText("Hidden")
        self.meta.setText(
            f"{metadata.width} × {metadata.height}   ·   {len(metadata.spans)} masked regions"
        )
        self.timeout.start(4000)

    def next_sample(self):
        try:
            raw, masked, metadata = sample_pair(SAMPLES[self.index])
        except ImportError:
            self.clear()
            self.meta.setText("Install NumPy, mss and OpenCV to compare frames.")
            self.control.setEnabled(False)
            return
        self._draw(self.raw, raw)
        self._draw(self.masked, masked)
        self.meta.setText(
            f"Synthetic frame {self.index + 1} of {len(SAMPLES)}   ·   {len(metadata.spans)} masked regions"
        )
        self.index = (self.index + 1) % len(SAMPLES)

    def toggle_playback(self):
        if self.timer.isActive():
            self.timer.stop()
            self.control.setText("Resume")
        else:
            self.timer.start()
            self.control.setText("Pause")

    def showEvent(self, event):
        super().showEvent(event)
        if self.demo:
            self.control.setText("Pause")
            self.timer.start()
            self.next_sample()

    def hideEvent(self, event):
        self.clear()
        super().hideEvent(event)
