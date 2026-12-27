"""Paint-only motion for the floating bar. Never move or fade the native window."""

import ctypes
import math
import sys
from collections import deque
from ctypes import wintypes

from PyQt5.QtCore import QPointF, QRectF, Qt, QVariantAnimation
from PyQt5.QtGui import QColor, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap
from PyQt5.QtWidgets import QApplication, QLineEdit, QWidget


def animations_enabled():
    if sys.platform != "win32":
        return QApplication.isEffectEnabled(Qt.UI_AnimateCombo)
    enabled = wintypes.BOOL()
    # SPI_GETCLIENTAREAANIMATION follows Windows' Animation effects setting.
    return bool(
        ctypes.windll.user32.SystemParametersInfoW(
            0x1042, 0, ctypes.byref(enabled), 0
        )
        and enabled.value
    )


class CommandEdit(QLineEdit):
    """A soft light travels along the input edge when a task changes state."""

    progress = 1.0
    color = QColor()

    def __init__(self):
        super().__init__()
        self.history = deque(maxlen=50)
        self.reset_cursor()
        self.textChanged.connect(self.reset_cursor)

    def reset_cursor(self):
        self.depth = 0
        self.draft = ""

    def remember(self, value):
        if value and (not self.history or self.history[-1] != value):
            self.history.append(value)
        self.reset_cursor()

    def keyPressEvent(self, event):
        if event.modifiers() != Qt.NoModifier or event.key() not in (Qt.Key_Up, Qt.Key_Down):
            return super().keyPressEvent(event)
        if not self.isEnabled():
            return
        depth = self.depth + (1 if event.key() == Qt.Key_Up else -1)
        if not 0 <= depth <= len(self.history):
            return
        draft = self.draft if self.depth else self.text()
        self.setText(self.history[-depth] if depth else draft)
        self.depth = depth
        self.draft = draft if depth else ""
        self.end(False)

    def paintEvent(self, event):
        super().paintEvent(event)
        if self.progress >= 1:
            return
        p = QPainter(self)
        width = self.width() - 20
        radius = width * .3
        center = 10 + width * self.progress
        beam = QLinearGradient(center - radius, 0, center + radius, 0)
        fade = QColor(self.color)
        fade.setAlpha(0)
        beam.setColorAt(0, fade)
        beam.setColorAt(.5, self.color)
        beam.setColorAt(1, fade)
        p.setOpacity(math.sin(math.pi * self.progress))
        p.fillRect(10, self.height() - 3, width, 2, beam)


class Mark(QWidget):
    def __init__(self, color):
        super().__init__()
        self.setFixedSize(21, 21)
        self.color = QColor(color)
        self.tone = "neutral"
        self.progress = 1.0

    def _piece(self, painter, path, delay):
        painter.save()
        if self.tone != "work" and self.progress < 1:
            t = max(0, (self.progress - delay) / (1 - delay))
            # The two pieces arrive a beat apart and spring into alignment.
            offset = (1 - t) ** 3 * math.cos(8 * t)
            painter.translate(18, 18 - 12 * offset)
            painter.scale(1 - .32 * offset, 1 - .32 * offset)
            painter.translate(-18, -18)
            painter.setOpacity(min(1, .18 + t * 5))
        painter.fillPath(path, self.color)
        painter.restore()

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.scale(self.width() / 36, self.height() / 36)
        if self.tone == "done":
            p.setPen(QPen(self.color, 4.6, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
            t = 1 - (1 - self.progress) ** 3
            path = QPainterPath(QPointF(5, 18))
            path.lineTo(5 + 9 * min(1, 3 * t), 18 + 9 * min(1, 3 * t))
            if t > 1 / 3:
                length = (3 * t - 1) / 2
                path.lineTo(14 + 17 * length, 27 - 19 * length)
            p.drawPath(path)
            return
        if self.tone == "work":
            p.setPen(QPen(self.color, 2.8, Qt.SolidLine, Qt.RoundCap))
            p.drawArc(QRectF(2, 2, 32, 32), int(-5760 * self.progress), 2050)
            p.translate(8.1, 9)
            p.scale(.55, .55)
        self.draw_logo(p)

    def draw_logo(self, p):
        # The tray build runs independently of web/static/workspace/mark.svg.
        path = QPainterPath()
        path.moveTo(2, 4)
        path.lineTo(34, 4)
        path.quadTo(36.5, 4, 35.2, 6.4)
        path.lineTo(29.5, 13.9)
        path.quadTo(28.5, 15.3, 26.7, 15.3)
        path.lineTo(9.3, 15.3)
        path.quadTo(7.5, 15.3, 6.5, 13.9)
        path.lineTo(0.8, 6.4)
        path.quadTo(-0.5, 4, 2, 4)
        self._piece(p, path, 0)
        path = QPainterPath()
        path.moveTo(10.2, 18)
        path.lineTo(25.8, 18)
        path.quadTo(28.5, 18, 27.1, 20.5)
        path.lineTo(19.5, 31.7)
        path.quadTo(18, 34, 16.5, 31.7)
        path.lineTo(8.9, 20.5)
        path.quadTo(7.5, 18, 10.2, 18)
        self._piece(p, path, .13)


def taskdive_icon():
    """Render the idle mark at native shell sizes, independent of HUD animation."""
    icon = QIcon()
    mark = Mark("#f62c38")
    for size in (16, 20, 24, 32, 40, 48, 64, 128, 256):
        image = QPixmap(size, size)
        image.fill(Qt.transparent)
        painter = QPainter(image)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.scale(size / 36, size / 36)
        mark.draw_logo(painter)
        painter.end()
        icon.addPixmap(image)
    return icon


class BarMotion(QVariantAnimation):
    """One clock shared by the mark and command line, idle between transitions."""

    def __init__(self, bar):
        super().__init__(bar)
        self.bar = bar
        self.setStartValue(0.0)
        self.setEndValue(1.0)
        self.valueChanged.connect(self._paint)

    def _paint(self, progress):
        self.bar.mark.progress = self.bar.command.progress = progress
        self.bar.mark.update()
        self.bar.command.update()

    def settle(self):
        self.stop()
        self._paint(1.0)

    def sync(self, tone, *, replay=False):
        changed = self.bar.mark.tone != tone
        self.bar.mark.tone = tone
        token = {"done": "read", "wait": "commit", "error": "danger"}.get(tone, "signal")
        self.bar.mark.color = self.bar.command.color = QColor(self.bar.colors[token])
        if not self.bar.isVisible() or not animations_enabled():
            self.settle()
        elif replay or changed or (tone == "work" and self.state() != self.Running):
            self.stop()
            self.setDuration(1450 if tone == "work" else 540)
            self.setLoopCount(-1 if tone == "work" else 1)
            self._paint(0.0)
            self.start()
        else:
            self.bar.mark.update()
            self.bar.command.update()
