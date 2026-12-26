"""A non-activating target outline. The transparent window never receives input."""

from math import ceil, floor

from PyQt5.QtCore import QRect, QTimer, Qt
from PyQt5.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen
from PyQt5.QtWidgets import QApplication, QWidget
from pydantic import ValidationError

from taskdive import AgentState, EventTopic, GroundSource, UIElementNode

from .styles import QSS_TOKENS

SOURCES = {
    GroundSource.UIA_FAST_PATH: ("UIA", QSS_TOKENS["ar-highlight"]),
    GroundSource.VLM_ROI_CROP: ("Vision", QSS_TOKENS["read"]),
    GroundSource.EPISODIC_CACHE: ("Recovery", QSS_TOKENS["commit"]),
}


def logical_bounds(bounds, screen: QRect, scale: float) -> QRect:
    """Convert desktop pixels to Qt logical coordinates relative to a screen origin."""
    x, y = screen.x(), screen.y()
    if (
        bounds.x >= x + screen.width() * scale
        or bounds.y >= y + screen.height() * scale
        or bounds.right <= x
        or bounds.bottom <= y
    ):
        return QRect()
    left = x + floor((bounds.x - x) / scale)
    top = y + floor((bounds.y - y) / scale)
    right = x + ceil(min(bounds.right - x, screen.width() * scale) / scale)
    bottom = y + ceil(min(bounds.bottom - y, screen.height() * scale) / scale)
    return QRect(left, top, right - left, bottom - top).intersected(screen)


def badge_rect(target: QRect, screen: QRect, width: int) -> QRect:
    height, gap = 28, 7
    width = min(width, screen.width())
    left = max(screen.left(), min(target.left(), screen.right() - width + 1))
    top = target.top() - height - gap
    if top < screen.top():
        top = min(target.bottom() + gap, screen.bottom() - height + 1)
    return QRect(left, max(screen.top(), top), width, height)


class TargetOverlay(QWidget):
    def __init__(self, hud):
        super().__init__(
            hud,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowTransparentForInput
            | Qt.WindowDoesNotAcceptFocus
            | Qt.NoDropShadowWindowHint,
        )
        self.hud = hud
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setFocusPolicy(Qt.NoFocus)
        self.setFont(QFont("Segoe UI", 10, QFont.DemiBold))
        self.expiry = QTimer(self)
        self.expiry.setSingleShot(True)
        self.expiry.timeout.connect(self.clear)
        self.label = ""
        self.home = None
        self.pinned = False
        self.step = -1
        hud.session.runEvent.connect(self.on_event)
        hud.session.changed.connect(self.check_step)

    def check_step(self):
        session = self.hud.session
        if (
            not session.active
            or (self.pinned and session.pending is None)
            or self.step != session.current
            or session.state in {AgentState.VERIFYING, AgentState.RECOVERING}
        ):
            self.clear()

    def clear(self):
        self.expiry.stop()
        self.pinned = False
        self.hide()
        self.label = ""
        if self.home is not None:
            self.hud.move(self.home)
            self.home = None

    def on_event(self, event):
        if event.topic == EventTopic.PLAN_COMPILED:
            self.clear()
        if event.topic != EventTopic.TARGET_GROUNDED:
            return
        self.clear()
        if not self.hud.isVisible():
            return
        try:
            node = UIElementNode.model_validate(
                event.payload.get("target", event.payload.get("node", event.payload))
            )
        except ValidationError:
            # An ID alone is insufficient to paint a reliable location.
            return
        self.highlight(node)

    def pin_review(self):
        """Use the approved geometry snapshot, never the last grounding event."""
        pending = self.hud.session.pending
        if pending and self.hud.isVisible():
            self.highlight(pending.step.target, pinned=True)

    def highlight(self, node: UIElementNode, *, pinned=False):
        self.clear()
        # Pick the screen with the largest visible share of the target.
        candidates = []
        for screen in QApplication.screens():
            scale = screen.devicePixelRatio()
            rect = logical_bounds(node.bounds, screen.geometry(), scale)
            if not rect.isEmpty():
                candidates.append(
                    (rect.width() * rect.height() * scale**2, screen, rect)
                )
        if not candidates:
            return
        _, screen, target = max(candidates, key=lambda candidate: candidate[0])
        desktop = screen.geometry()
        name, self.color = SOURCES[node.source]
        self.label = f"{name}  ·  {node.confidence:.0%}"
        self.pinned = pinned
        self.line_style = (
            Qt.DashLine
            if node.source == GroundSource.VLM_ROI_CROP and not pinned
            else Qt.SolidLine
        )
        if pinned:
            self.label = "Approval  ·  " + self.label
            self.color = QSS_TOKENS["commit"]
        self.step = self.hud.session.current
        width = QFontMetrics(self.font()).horizontalAdvance(self.label) + 26
        badge = badge_rect(target, desktop, width)
        outline = target.adjusted(-4, -4, 4, 4).intersected(desktop)
        bounds = outline.united(badge).adjusted(-3, -3, 3, 3).intersected(desktop)
        self.outline = outline.translated(-bounds.topLeft())
        self.badge = badge.translated(-bounds.topLeft())

        if self.hud.geometry().intersects(bounds):
            alternate = self.hud.geometry()
            alternate.moveBottom(screen.availableGeometry().bottom() - 12)
            if not alternate.intersects(bounds):
                self.home = self.hud.pos()
                self.hud.move(alternate.topLeft())

        self.winId()
        self.windowHandle().setScreen(screen)
        self.setGeometry(bounds)
        self.show()
        self.update()
        if not pinned:
            self.expiry.start(5000)

    def paintEvent(self, event):
        if not self.label:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        edge = self.outline.adjusted(2, 2, -2, -2)
        p.setPen(QPen(Qt.white, 5))
        p.drawRoundedRect(edge, 7, 7)
        p.setPen(QPen(QColor(self.color), 3, self.line_style, Qt.RoundCap))
        p.drawRoundedRect(edge, 7, 7)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(self.color))
        p.drawRoundedRect(self.badge, 7, 7)
        p.setPen(Qt.white)
        p.drawText(self.badge, Qt.AlignCenter, self.label)
