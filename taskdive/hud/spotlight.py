"""Frameless Spotlight command bar with a run-scoped status strip."""

import ctypes
import sys

from contextlib import suppress

from PyQt5.QtCore import QEvent, QPoint, QRectF, Qt, QTimer
from PyQt5.QtGui import (
    QColor,
    QCursor,
    QIcon,
    QPainter,
    QPainterPath,
    QPolygon,
    QRegion,
)
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from taskdive import AgentState

from .frames import FramePreview
from .hotkey import VK_ESCAPE, SpotlightHotkey
from .overlay import TargetOverlay
from .pill import ApprovalPill
from .session import HudSession
from .styles import QSS_TOKENS, map_agent_state_to_hud_state, render_qss

IDLE_TIMEOUT_MS = 30_000
INPUT_EVENTS = {
    QEvent.KeyPress,
    QEvent.InputMethod,
    QEvent.Shortcut,
    QEvent.MouseButtonPress,
    QEvent.MouseButtonRelease,
    QEvent.MouseMove,
    QEvent.Wheel,
    QEvent.TouchBegin,
    QEvent.TouchUpdate,
}

STATES = {
    AgentState.IDLE: ("Ready", "neutral"),
    AgentState.CAPTURING: ("Capturing", "work"),
    AgentState.GROUNDING: ("Grounding", "work"),
    AgentState.AWAITING_APPROVAL: ("Approval required", "wait"),
    AgentState.EXECUTING: ("Executing", "work"),
    AgentState.VERIFYING: ("Verifying", "work"),
    AgentState.RECOVERING: ("Recovering", "wait"),
    AgentState.INTERRUPTED: ("Interrupted", "wait"),
    AgentState.FAILED: ("Failed", "error"),
    AgentState.COMPLETED: ("Completed", "done"),
}

STYLE = render_qss("""
QWidget { font: 14px "Segoe UI"; color: {{ink}}; }
QFrame#card { background: {{hud-fill}}; border: 2px solid {{line}}; border-radius: 20px; }
QFrame#card[hudState="listening"],
QFrame#card[hudState="executing"] { border-color: {{accent}}; }
QFrame#card[hudState="grounding"] { border-color: {{change}}; }
QFrame#card[hudState="interrupted"] { border-color: {{commit}}; }
QLabel#title { font-size: 17px; font-weight: 700; }
QLabel#hint, QLabel#trail, QLabel#mode { color: {{muted}}; font-size: 13px; }
QLabel#recovery { color: {{ink}}; background: {{canvas}}; border: 1px solid {{line}};
                  border-left: 3px solid {{accent}}; border-radius: {{r-control}};
                  padding: {{space-2}} {{space-3}}; font-size: {{body}}; }
QLabel#recovery[phase="healing"], QLabel#recovery[phase="retry"] {
    background: {{commit-bg}}; border-left-color: {{commit}};
}
QLabel#recovery[phase="restored"] { background: {{read-bg}}; border-left-color: {{read}}; }
QLabel#state { border-radius: 7px; padding: 5px 10px; font-size: 13px; font-weight: 600; }
QLabel[tone="neutral"] { color: {{muted}}; background: {{inset}}; }
QLabel[tone="work"] { color: {{accent}}; background: {{tint}}; }
QLabel[tone="wait"] { color: {{commit}}; background: {{commit-bg}}; }
QLabel[tone="done"] { color: {{read}}; background: {{read-bg}}; }
QLabel[tone="error"] { color: {{danger}}; background: {{danger-bg}}; }
QLineEdit { font-size: 16px; color: {{ink}}; border: 2px solid {{control}};
            border-radius: 10px; background: {{surface}}; padding: 9px 12px; }
QLineEdit:focus { border-color: {{accent}}; }
QLineEdit:disabled { background: {{canvas}}; border-color: {{line}}; }
QPushButton { border: 2px solid transparent; border-radius: 9px;
              padding: 7px 12px; background: {{inset}}; font-weight: 600; }
QPushButton:hover { background: {{line}}; }
QPushButton:pressed { background: {{tint}}; border-color: {{accent}}; }
QPushButton:disabled { background: {{inset}}; color: {{muted}}; }
QPushButton#primary { background: {{accent}}; color: white; }
QPushButton#primary:hover { background: {{accent-hover}}; }
QPushButton#primary:pressed { background: {{accent-hover}}; border-color: {{ink}}; }
QPushButton#primary:disabled { background: {{inset}}; color: {{muted}}; }
QPushButton:focus, QPushButton#primary:focus { border-color: {{ink}}; }
QPushButton#exit { background: transparent; padding: 2px; font-size: 19px; }
QPushButton#exit:hover { background: {{danger-bg}}; color: {{danger}}; }
""")


class Mark(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(32, 32)

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(QSS_TOKENS["accent"]))
        p.drawRoundedRect(self.rect(), 10, 10)
        p.setBrush(Qt.white)
        for points in [
            [(5, 8), (27, 8), (23, 13), (9, 13)],
            [(10, 15), (22, 15), (16, 25)],
        ]:
            p.drawPolygon(QPolygon([QPoint(x, y) for x, y in points]))


class Spotlight(QWidget):
    def __init__(self, session: HudSession, *, demo=False, live=False):
        super().__init__(
            None,
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.NoDropShadowWindowHint,
        )
        self.hotkey = SpotlightHotkey()
        self.stop_key = SpotlightHotkey(key=VK_ESCAPE, modifiers=0)
        self.tray = None
        self.session = session
        self.demo = demo
        self.live = live
        self.compact = False
        self.last_external_hwnd: int | None = None
        self.setWindowTitle("TaskDive Spotlight")
        self.setStyleSheet(STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.card = QFrame(objectName="card")
        outer.addWidget(self.card)
        self.layout_card = QVBoxLayout(self.card)
        self.layout_card.setContentsMargins(22, 18, 22, 18)
        self.layout_card.setSpacing(14)
        header = QHBoxLayout()
        self.mark = Mark()
        header.addWidget(self.mark)
        self.title = QLabel("Spotlight", objectName="title")
        header.addWidget(self.title)
        self.mode = QLabel("Simulation" if demo else "TaskDive", objectName="mode")
        header.addWidget(self.mode)
        header.addStretch()
        self.status = QLabel(objectName="state")
        header.addWidget(self.status)
        self.close_button = QPushButton("×", objectName="exit")
        self.close_button.setFixedSize(32, 32)
        self.close_button.setAccessibleName("Quit Spotlight")
        self.close_button.setToolTip("Quit Spotlight")
        self.close_button.clicked.connect(self.close)
        header.addWidget(self.close_button)
        self.layout_card.addLayout(header)
        row = QHBoxLayout()
        self.command = QLineEdit()
        self.command.setAccessibleName("Task command")
        self.command.setMaxLength(800 if live else 512)
        self.command.setClearButtonEnabled(True)
        self.command.setInputMethodHints(Qt.ImhNoPredictiveText)
        self.command.returnPressed.connect(self.submit)
        self.command.textChanged.connect(self._enable_action)
        row.addWidget(self.command, 1)
        self.action = QPushButton(objectName="primary")
        self.action.setMinimumSize(104, 44)
        self.action.clicked.connect(self._action)
        row.addWidget(self.action)
        self.layout_card.addLayout(row)
        self.pill = ApprovalPill(self)
        self.pill.drawerChanged.connect(self.fit_review)
        self.layout_card.addWidget(self.pill)
        self.footer = QHBoxLayout()
        self.trail = QLabel(objectName="trail")
        self.trail.setTextFormat(Qt.PlainText)
        self.trail.setWordWrap(live)
        self.hint = QLabel("Esc to clear", objectName="hint")
        self.footer.addWidget(self.trail, 1)
        self.footer.addWidget(self.hint)
        self.compare = QPushButton("Compare frames")
        self.compare.setMinimumWidth(154)
        self.compare.setAccessibleName("Compare frames")
        self.compare.setToolTip("Compare raw and token-masked frames (Ctrl+I)")
        self.compare.setShortcut("Ctrl+I")
        self.compare.setCheckable(True)
        self.footer.addWidget(self.compare)
        self.layout_card.addLayout(self.footer)
        self.recovery_notice = QLabel(objectName="recovery")
        self.recovery_notice.setWordWrap(True)
        self.recovery_notice.setTextFormat(Qt.PlainText)
        self.layout_card.addWidget(self.recovery_notice)
        self.overlay = TargetOverlay(self)
        self.preview = FramePreview(self)
        self.layout_card.addWidget(self.preview)
        self.compare.toggled.connect(self.toggle_preview)
        self.idle_timer = QTimer(self)
        self.idle_timer.setSingleShot(True)
        self.idle_timer.setTimerType(Qt.PreciseTimer)
        self.idle_timer.timeout.connect(self._dismiss_idle)
        for widget in (self, *self.findChildren(QWidget)):
            if widget.window() is self:
                widget.setMouseTracking(True)
                widget.installEventFilter(self)
        session.changed.connect(self.refresh)
        self.refresh()
        if sys.platform == "win32" and QApplication.platformName() == "windows":
            with suppress(Exception):
                pref = ctypes.c_int(2)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    int(self.winId()), 33, ctypes.byref(pref), ctypes.sizeof(pref)
                )

    def eventFilter(self, obj, event):
        if event.type() in INPUT_EVENTS and self.idle_timer.isActive():
            self.idle_timer.start(IDLE_TIMEOUT_MS)
        return super().eventFilter(obj, event)

    def _sync_idle_timer(self):
        if self.session.active or not self.isVisible():
            self.idle_timer.stop()
        elif not self.idle_timer.isActive():
            self.idle_timer.start(IDLE_TIMEOUT_MS)

    def _dismiss_idle(self):
        if self.session.active or not self.isVisible():
            return
        if self.hotkey.hwnd or self.tray is not None:
            self.hide()
        else:
            # A hidden standalone window would have no way to reopen.
            self.close()

    def capture_foreground_target(self) -> None:
        """Remember the active non-Spotlight desktop HWND before focusing HUD."""
        if sys.platform != "win32":
            return
        try:
            fg = int(ctypes.windll.user32.GetForegroundWindow())
            if fg and fg != int(self.winId()):
                self.last_external_hwnd = fg
        except Exception:
            pass

    def present(self):
        # The tray or shortcut can bring an already visible bar back to focus.
        if self.idle_timer.isActive():
            self.idle_timer.start(IDLE_TIMEOUT_MS)
        self.capture_foreground_target()
        screen = QApplication.screenAt(QCursor.pos()) or QApplication.primaryScreen()
        area = screen.availableGeometry()
        self.setFixedWidth(min(area.width(), 736))
        self.adjustSize()
        self.move(area.x() + (area.width() - self.width()) // 2, area.top() + 12)
        self.show()
        self.raise_()
        self.activateWindow()
        if self.session.pending:
            (self.pill.body if self.pill.editing else self.pill).setFocus()
            self.overlay.pin_review()
        else:
            (self.action if self.session.active else self.command).setFocus()

    def enable_hotkey(self):
        if QApplication.platformName() == "windows" and self.hotkey.register(self):
            self.hint.setText("Ctrl + Space   ·   Toggle")
        else:
            self.hint.setText("Shortcut unavailable   ·   Use this window")

    def enable_workflows(self, callback):
        def show_site():
            if self.session.active:
                return
            try:
                callback()
            except OSError:
                self.trail.setText("Could not open Workflows. Check the project folder.")
                return
            if self.hotkey.hwnd:
                self.hide()

        self.workflows = QPushButton("Workflows ↗")
        self.workflows.setAccessibleName("Open Workflows")
        self.workflows.setMouseTracking(True)
        self.workflows.installEventFilter(self)
        self.workflows.clicked.connect(show_site)
        self.footer.addWidget(self.workflows)

    def enable_tray(self):
        """Keep the shortcut registered while the command bar is dismissed."""
        self.close_button.setAccessibleName("Hide Spotlight")
        self.close_button.setToolTip("Hide Spotlight · Ctrl+Space to reopen")
        self.tray = QSystemTrayIcon(QIcon(self.mark.grab()), self)
        self.tray.setToolTip("TaskDive Spotlight · Ctrl+Space")
        menu = QMenu(self)
        menu.addAction("Show Spotlight", self.present)
        if hasattr(self, "workflows"):
            self.site_action = menu.addAction("Open Workflows", self.workflows.click)
        menu.addSeparator()
        menu.addAction("Quit TaskDive", self.quit_from_tray)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.tray.show()

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.Trigger:
            self.present()

    def quit_from_tray(self):
        self.tray.hide()
        self.tray = None
        self.close()
        QApplication.quit()

    def toggle_preview(self, visible):
        self.overlay.clear()
        self.preview.setVisible(visible)
        self.update_preview_label()
        self.layout_card.activate()
        self.layout().activate()
        self.adjustSize()

    def update_preview_label(self):
        if self.compare.isChecked():
            text = "Close frames" if self.compact else "Close preview"
        else:
            text = "Frames" if self.compact else "Compare frames"
        self.compare.setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        path = QPainterPath()
        path.addRoundedRect(QRectF(self.rect()), 18, 18)
        self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        if not hasattr(self, "preview"):
            return
        compact = event.size().width() < 535
        if compact == self.compact:
            return
        self.compact = compact
        self.mode.setVisible(not compact)
        self.hint.setVisible(not compact and self.session.pending is None)
        self.status.setWordWrap(compact)
        self.status.setMaximumWidth(117 if compact else 16777215)
        self.trail.setWordWrap(compact or self.live)
        self.compare.setMinimumWidth(0 if compact else 154)
        self.pill.set_compact(compact)
        self.update_preview_label()
        self.update_title(self.session.pending is not None)

    def update_title(self, reviewing):
        title = "Review action" if reviewing else "Spotlight"
        if self.demo and self.compact:
            title = "Demo review" if reviewing else "Spotlight demo"
        self.title.setText(title)

    def changeEvent(self, event):
        if (
            event.type() == QEvent.ActivationChange
            and not self.isActiveWindow()
            and hasattr(self, "preview")
            and not self.demo
        ):
            self.preview.conceal()
        super().changeEvent(event)

    def nativeEvent(self, event_type, message):
        if hasattr(self, "stop_key") and self.stop_key.matches(message):
            self.session.interrupt()
            self.present()
            return True, 0
        if hasattr(self, "hotkey") and self.hotkey.matches(message):
            if self.live and self.session.active:
                self.session.interrupt()
                self.present()
            elif self.isVisible() and self.isActiveWindow():
                self.hide()
            else:
                self.present()
            return True, 0
        return super().nativeEvent(event_type, message)

    def _enable_action(self):
        self.action.setEnabled(self.session.active or bool(self.command.text().strip()))

    def _action(self):
        if self.session.active:
            self.session.interrupt()
        else:
            self.submit()

    def submit(self):
        command = self.command.text().strip()
        if command and not self.session.active:
            self.command.setText("")
            self.session.start(command)

    def refresh(self):
        self._sync_idle_timer()
        active = self.session.active
        if hasattr(self, "workflows"):
            self.workflows.setVisible(not active)
        if hasattr(self, "site_action"):
            self.site_action.setEnabled(not active)
        label, tone = STATES[self.session.state]
        reviewing = self.session.pending is not None
        if self.session.awaiting_revision:
            label = "Waiting for revised action"
        elif reviewing:
            label = "◆  Approval required"
        recovery = self.session.recovery
        show_recovery = (
            recovery is not None
            and not reviewing
            and self.session.state
            in {
                AgentState.RECOVERING,
                AgentState.VERIFYING,
                AgentState.GROUNDING,
                AgentState.COMPLETED,
                AgentState.FAILED,
            }
        )
        self.recovery_notice.setVisible(show_recovery)
        if show_recovery:
            self.recovery_notice.setText(recovery.detail())
            if self.recovery_notice.property("phase") != recovery.phase:
                self.recovery_notice.setProperty("phase", recovery.phase)
                self.recovery_notice.style().unpolish(self.recovery_notice)
                self.recovery_notice.style().polish(self.recovery_notice)
            if active:
                label, tone = {
                    "healing": ("Recovering", "wait"),
                    "checking": ("Verifying recovery", "work"),
                    "restored": ("Recovered", "done"),
                    "retry": ("Recovery not verified", "wait"),
                }[recovery.phase]
        else:
            self.recovery_notice.clear()
        self.update_title(reviewing)
        if reviewing:
            self.compare.setChecked(False)
            self.overlay.clear()
        for widget in (self.command, self.action, self.compare):
            widget.setVisible(not reviewing)
        if self.live:
            self.compare.hide()
        self.hint.setVisible(not reviewing and not self.compact)
        self.pill.sync()
        hud_state = map_agent_state_to_hud_state(self.session.state)
        self.card.setProperty("hudState", hud_state)
        self.card.style().unpolish(self.card)
        self.card.style().polish(self.card)
        self.status.setText(label)
        self.status.setProperty("tone", tone)
        self.status.setProperty("hudState", hud_state)
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        was_editable = self.command.isEnabled()
        self.command.setEnabled(not active)
        placeholder = (
            "Type a command to simulate…" if self.demo else "What should TaskDive do?"
        )
        if self.live:
            placeholder = "Open Notepad and type Hello"
        self.command.setPlaceholderText(
            "Press Esc to interrupt" if active else placeholder
        )
        self.action.setText(
            "Stop" if active else ("Simulate" if self.demo else "Start")
        )
        self._enable_action()
        self.trail.setText(
            self.session.breadcrumbs()
            or (
                "Sample steps only · No desktop actions"
                if self.demo
                else "Enter to start"
            )
        )
        if self.live:
            self.trail.setText(self.session.detail or "Enter to run on this PC")
        if reviewing:
            self.trail.setText(self.session.breadcrumbs() or "External action")
            if not self.isVisible():
                self.setAttribute(Qt.WA_ShowWithoutActivating, True)
                self.show()
                self.setAttribute(Qt.WA_ShowWithoutActivating, False)
        elif active and was_editable:
            self.action.setFocus()
        elif not active:
            self.command.setFocus()
        self.layout_card.activate()
        self.layout().activate()
        self.adjustSize()

        if reviewing:
            self.overlay.pin_review()

    def fit_review(self):
        self.overlay.clear()
        self.pill.layout().activate()
        self.layout_card.activate()
        self.layout().activate()
        self.adjustSize()
        self.overlay.pin_review()

    def keyPressEvent(self, event):
        if self.session.pending and self.pill.handle_key(event):
            return
        if event.key() == Qt.Key_Escape:
            if self.session.active:
                self.session.interrupt()
            elif self.command.text():
                self.command.setText("")
            elif self.hotkey.hwnd:
                self.hide()
            return
        super().keyPressEvent(event)

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_idle_timer()

    def hideEvent(self, event):
        self.idle_timer.stop()
        self.overlay.clear()
        super().hideEvent(event)

    def closeEvent(self, event):
        if self.tray is not None:
            self.session.interrupt()
            self.command.clear()
            self.hide()
            event.ignore()
            return
        self.stop_key.release()
        self.hotkey.release()
        self.session.close()
        super().closeEvent(event)
