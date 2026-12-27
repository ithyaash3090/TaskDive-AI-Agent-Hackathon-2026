"""Frameless TaskDive command bar with a run-scoped status strip."""

import ctypes
import sys

from contextlib import suppress
from ctypes import wintypes

from PyQt5.QtCore import QEvent, QPoint, QRectF, Qt, QTimer
from PyQt5.QtGui import (
    QColor,
    QCursor,
    QPainterPath,
    QPalette,
    QRegion,
)
from PyQt5.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)

from taskdive import AgentState

from .frames import FramePreview
from .hotkey import VK_ESCAPE, SpotlightHotkey
from .motion import BarMotion, CommandEdit, Mark, taskdive_icon
from .overlay import TargetOverlay
from .pill import ApprovalPill
from .session import HudSession
from .styles import map_agent_state_to_hud_state, render_qss
from .styles.appearance import glass_colors, system_colors, transparency_enabled

WM_SETTINGCHANGE = 0x001A
WM_THEMECHANGED = 0x031A
DWMWA_BORDER_COLOR = 34
DWMWA_COLOR_NONE = 0xFFFFFFFE
IDLE_TIMEOUT_MS = 30_000
BAR_WIDTH = 616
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

STYLE = """
QWidget { font: 14px "Segoe UI"; }
QLabel, QPushButton, QPlainTextEdit { color: {{ink}}; }
QMenu, QToolTip { background: {{hud-fill}}; color: {{ink}}; border: 1px solid {{line}};
                  padding: 5px; }
QMenu::item { padding: 7px 22px 7px 12px; border-radius: 5px; }
QMenu::item:selected { color: {{accent}}; background: {{tint}}; }
QMenu::item:disabled { color: {{muted}}; }
QMenu::separator { height: 1px; margin: 4px; background: {{line}}; }
QFrame#card { background: {{hud-fill}}; border: 1px solid {{line}}; border-radius: {{r-hud}}; }
QLabel#title { font-size: 15px; font-weight: 600; }
QLabel#hint, QLabel#trail, QLabel#mode { color: {{muted}}; font-size: 12px; }
QLabel#recovery { color: {{ink}}; background: {{canvas}}; border: 1px solid {{line}};
                  border-left: 3px solid {{accent}}; border-radius: {{r-control}};
                  padding: {{space-2}} {{space-3}}; font-size: {{body}}; }
QLabel#recovery[phase="healing"], QLabel#recovery[phase="retry"] {
    background: {{commit-bg}}; border-left-color: {{commit}};
}
QLabel#recovery[phase="restored"] { background: {{read-bg}}; border-left-color: {{read}}; }
QLabel#state { border-radius: 5px; padding: 3px 8px; font-size: 12px; font-weight: 600; }
QLabel[tone="neutral"] { color: {{muted}}; background: {{inset}}; }
QLabel[tone="work"] { color: {{accent}}; background: {{tint}}; }
QLabel[tone="wait"] { color: {{commit}}; background: {{commit-bg}}; }
QLabel[tone="done"] { color: {{read}}; background: {{read-bg}}; }
QLabel[tone="error"] { color: {{danger}}; background: {{danger-bg}}; }
QLineEdit, QPlainTextEdit { selection-background-color: {{primary}}; selection-color: white; }
QLineEdit { font-size: 15px; border: 1px solid {{control}};
            border-radius: 8px; background: {{surface}}; padding: 10px 12px; }
QLineEdit:focus { border-color: {{signal}}; }
QLineEdit:disabled { background: {{canvas}}; border-color: {{line}}; }
QPushButton { border: 1px solid transparent; border-radius: 7px;
              padding: 6px 12px; background: {{inset}}; font-weight: 600; }
QPushButton:hover { background: {{line}}; }
QPushButton:pressed { background: {{tint}}; border-color: {{accent}}; }
QPushButton:disabled { background: {{inset}}; color: {{muted}}; }
QPushButton#primary { background: {{primary}}; color: white; }
QPushButton#primary:hover { background: {{primary-hover}}; }
QPushButton#primary:pressed { background: {{primary-hover}}; border-color: {{ink}}; }
QPushButton#primary:disabled { background: {{inset}}; color: {{muted}}; }
QPushButton:focus, QPushButton#primary:focus { border-color: {{ink}}; }
QPushButton#exit { background: transparent; color: {{muted}}; padding: 0; font-size: 18px; }
QPushButton#exit:hover { background: {{inset}}; color: {{ink}}; }
QPushButton#openWorkflows { background: transparent; color: {{muted}};
                           font-size: 12px; padding: 4px 6px; }
QPushButton#openWorkflows:hover { background: {{inset}}; color: {{ink}}; }
"""

GLASS_STYLE = """
QFrame#card {
    background: qlineargradient(x1:0, y1:0, x2:0.65, y2:1,
        stop:0 {{glass-top}}, stop:1 {{glass-bottom}});
    border: 1px solid {{glass-rim}};
    border-top-color: {{glass-edge}};
    border-radius: {{r-hud}};
}
QLineEdit { background: {{glass-well}}; border-color: {{glass-rim}}; }
QLineEdit:focus { border-color: {{glass-focus}}; }
QPushButton#primary:disabled { background: {{glass-well}}; border-color: {{glass-rim}}; }
QPushButton#section:hover, QPushButton#openWorkflows:hover { background: {{glass-well}}; }
"""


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
        self.glass = live and transparency_enabled()
        if self.glass:
            self.setAttribute(Qt.WA_TranslucentBackground)
        self.compact = False
        self._positions: dict[str, QPoint] = {}
        self._drag_offset = None
        self._drag_origin = None
        self.last_external_hwnd: int | None = None
        self.setWindowTitle("TaskDive")
        self.setWindowIcon(taskdive_icon())
        self.command = CommandEdit()
        self.draft_event = None
        self.review_run_id = None
        self.command.textChanged.connect(self._unlink_draft)
        self.command_fields = [self.command]
        # Commands can contain private messages. History lives only in this window.
        self.task_history = self.command.history.copy()
        self.reminder_history = self.command.history.copy()
        self._panels = [(self, STYLE + GLASS_STYLE if self.glass else STYLE)]
        self._system_colors = None
        self.colors = None
        self.sync_appearance()
        QApplication.instance().paletteChanged.connect(self.sync_appearance)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.card = QFrame(objectName="card")
        outer.addWidget(self.card)
        self.layout_card = QVBoxLayout(self.card)
        margins = (18, 13, 18, 12) if self.glass else (16, 10, 16, 10)
        self.layout_card.setContentsMargins(*margins)
        self.layout_card.setSpacing(9 if self.glass else 10)
        header_row = QHBoxLayout()
        self.header = QWidget()
        self.header.setCursor(Qt.OpenHandCursor)
        header = QHBoxLayout(self.header)
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.mark = Mark(self.colors["signal"])
        self.motion = BarMotion(self)
        header.addWidget(self.mark)
        self.title = QLabel("TaskDive", objectName="title")
        header.addWidget(self.title)
        self.mode = QLabel("Simulation" if demo else "Desktop", objectName="mode")
        self.mode.setVisible(demo)
        header.addWidget(self.mode)
        header.addStretch()
        self.status = QLabel(objectName="state")
        header.addWidget(self.status)
        for label in (self.mark, self.title, self.mode, self.status):
            label.setAttribute(Qt.WA_TransparentForMouseEvents)
        header_row.addWidget(self.header, 1)
        self.close_button = QPushButton("×", objectName="exit")
        self.close_button.setFixedSize(26, 26)
        self.close_button.setAccessibleName("Quit TaskDive")
        self.close_button.setToolTip("Quit TaskDive")
        self.close_button.clicked.connect(self.close)
        header_row.addWidget(self.close_button)
        self.layout_card.addLayout(header_row)
        row = QHBoxLayout()
        self.command.setAccessibleName("Task command")
        self.command.setMaxLength(800 if live else 512)
        self.command.setClearButtonEnabled(True)
        self.command.setInputMethodHints(Qt.ImhNoPredictiveText)
        self.command.returnPressed.connect(self.submit)
        self.command.textChanged.connect(self._enable_action)
        row.addWidget(self.command, 1)
        self.action = QPushButton(objectName="primary")
        self.action.setMinimumWidth(76)
        self.action.setFixedHeight(self.command.sizeHint().height())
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
                # Qt draws the rounded edge and border.
                border = wintypes.DWORD(DWMWA_COLOR_NONE)
                ctypes.windll.dwmapi.DwmSetWindowAttribute(
                    wintypes.HWND(int(self.winId())),
                    DWMWA_BORDER_COLOR,
                    ctypes.byref(border),
                    ctypes.sizeof(border),
                )

    def style_panel(self, panel, template):
        self._panels.append((panel, template))
        panel.setStyleSheet(render_qss(template, self.colors))

    def sync_appearance(self):
        colors = system_colors()
        if colors is self._system_colors:
            if hasattr(self, "motion"):
                self.motion.sync(self.mark.tone)
            return
        self._system_colors = colors
        if self.glass:
            colors = glass_colors(colors)
        self.colors = colors
        # Restyle in place. Rebuilding the bar would discard an in-progress edit.
        for panel, template in self._panels:
            panel.setStyleSheet(render_qss(template, colors))
        # A QSS text color forces Qt 5 to paint placeholder text at half opacity.
        palette = QApplication.palette()
        palette.setColor(QPalette.Window, QColor(colors["hud-fill"]))
        palette.setColor(QPalette.Text, QColor(colors["ink"]))
        palette.setColor(QPalette.PlaceholderText, QColor(colors["muted"]))
        self.setPalette(palette)
        for field in self.command_fields:
            field.setPalette(palette)
        if hasattr(self, "motion"):
            self.motion.sync(self.mark.tone)

    def eventFilter(self, obj, event):
        if obj is self.command and event.type() == QEvent.Resize:
            self.action.setFixedHeight(event.size().height())
        if event.type() in INPUT_EVENTS and self.idle_timer.isActive():
            self.idle_timer.start(IDLE_TIMEOUT_MS)
        if obj is self.header and self._handle_drag(event):
            return True
        return super().eventFilter(obj, event)

    def _handle_drag(self, event):
        kind = event.type()
        if kind == QEvent.MouseButtonPress and event.button() == Qt.LeftButton:
            self._drag_origin = self.pos()
            self._drag_offset = event.globalPos() - self._drag_origin
            self.header.setCursor(Qt.ClosedHandCursor)
            return True
        if self._drag_offset is None:
            return False
        if kind == QEvent.MouseMove and event.buttons() & Qt.LeftButton:
            # Keep the grab point under the cursor while crossing monitors.
            self.move(event.globalPos() - self._drag_offset)
            return True
        released = kind == QEvent.MouseButtonRelease and event.button() == Qt.LeftButton
        if released:
            self.move(event.globalPos() - self._drag_offset)
        elif kind not in (QEvent.UngrabMouse, QEvent.Hide):
            return False
        if self.pos() != self._drag_origin:
            pointer = self.pos() + self._drag_offset
            screen = QApplication.screenAt(pointer) or self.screen()
            # A manual drag supersedes a temporary move to reveal a target.
            self.overlay.home = None
            self._place_on(screen, remember=True)
            if released and not self.session.active:
                self.motion.sync(self.mark.tone, replay=True)
        self._drag_offset = None
        self._drag_origin = None
        self.header.setCursor(Qt.OpenHandCursor)
        return released

    def _place_on(self, screen, *, remember=False):
        area = screen.availableGeometry()
        if remember:
            if self.width() > area.width():
                self.setFixedWidth(area.width())
                self.adjustSize()
            offset = self.pos() - area.topLeft()
        else:
            default = QPoint((area.width() - self.width()) // 2, 12)
            offset = self._positions.get(screen.name(), default)
        x = max(0, min(offset.x(), area.width() - self.width()))
        y = max(0, min(offset.y(), area.height() - self.height()))
        bounded = QPoint(x, y)
        if remember:
            self._positions[screen.name()] = bounded
        self.move(area.topLeft() + bounded)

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
        """Remember the active external desktop HWND before focusing the bar."""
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
        self.setFixedWidth(min(area.width(), BAR_WIDTH))
        if self.live and not self.isVisible() and self.session.state == AgentState.COMPLETED:
            # Clear only the presentation. Keep the completed run in the ledger.
            self.status.hide()
            self.recovery_notice.hide()
            self.trail.setText("Enter to run")
            self.motion.sync("neutral")
        self.fit_content()
        self._place_on(screen)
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
            self.hint.setText("Ctrl + Space")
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

        self.workflows = QPushButton("Workflows ↗", objectName="openWorkflows")
        self.workflows.setAccessibleName("Open Workflows")
        self.workflows.setMouseTracking(True)
        self.workflows.installEventFilter(self)
        self.workflows.clicked.connect(show_site)
        self.footer.addWidget(self.workflows)

    def enable_tray(self):
        """Keep the shortcut registered while the command bar is dismissed."""
        self.close_button.setAccessibleName("Hide TaskDive")
        self.close_button.setToolTip("Hide TaskDive · Ctrl+Space to reopen")
        self.tray = QSystemTrayIcon(self.windowIcon(), self)
        self.tray.setToolTip("TaskDive · Ctrl+Space")
        menu = QMenu(self)
        menu.aboutToShow.connect(self.sync_appearance)
        menu.addAction("Show TaskDive", self.present)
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
        if not self.glass:
            path = QPainterPath()
            radius = int(self.colors["r-hud"].removesuffix("px"))
            path.addRoundedRect(QRectF(self.rect()), radius, radius)
            self.setMask(QRegion(path.toFillPolygon().toPolygon()))
        if not hasattr(self, "preview"):
            return
        if self._positions and self._drag_offset is None and self.overlay.home is None:
            self._place_on(self.screen())
        compact = event.size().width() < 535
        if compact == self.compact:
            return
        self.compact = compact
        self.mode.setVisible(self.demo and not compact)
        self.hint.setVisible(not compact and self.session.pending is None)
        self.status.setWordWrap(compact)
        self.status.setMaximumWidth(117 if compact else 16777215)
        self.trail.setWordWrap(compact or self.live)
        self.compare.setMinimumWidth(0 if compact else 154)
        self.pill.set_compact(compact)
        self.update_preview_label()
        self.update_title(self.session.pending is not None)

    def update_title(self, reviewing):
        title = "Review action" if reviewing else "TaskDive"
        if self.demo and self.compact:
            title = "Demo review" if reviewing else "TaskDive demo"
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
        if event_type == b"windows_generic_MSG" and hasattr(self, "colors"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message in (WM_SETTINGCHANGE, WM_THEMECHANGED):
                QTimer.singleShot(0, self.sync_appearance)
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

    def remember_command(self, command):
        self.command.remember(command)

    def _unlink_draft(self):
        # Editing, clearing or recalling a command detaches the scheduled draft.
        self.draft_event = None
        self.review_run_id = None

    def submit(self):
        command = self.command.text().strip()
        if command and not self.session.active:
            self.remember_command(command)
            for history in (self.task_history, self.reminder_history):
                if not history or history[-1] != command:
                    history.append(command)
            event = self.draft_event
            run_id = self.review_run_id
            self.command.setText("")
            self.session.start(command, run_id=run_id, draft_event=event)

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
        self.motion.sync("wait" if reviewing else tone)
        self.status.setText(label)
        # The approval panel already shows the risk badge beside the action.
        self.status.setVisible(not reviewing and self.session.state != AgentState.IDLE)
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
            placeholder = "What would you like to do?"
        self.command.setPlaceholderText(
            "Press Esc to interrupt" if active else placeholder
        )
        self.action.setText(
            "Stop" if active else ("Simulate" if self.demo else "Run")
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
            self.trail.setText(self.session.detail or "Enter to run")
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

    def fit_content(self):
        # Hidden panels and wrapped labels can leave a stale height-for-width hint.
        for layout in (self.layout_card, self.layout()):
            layout.invalidate()
            layout.activate()
        height = self.layout().totalHeightForWidth(self.width())
        self.resize(self.width(), height if height > 0 else self.sizeHint().height())

    def showEvent(self, event):
        self.sync_appearance()
        super().showEvent(event)
        self.fit_content()
        self.motion.sync(self.mark.tone, replay=True)
        self._sync_idle_timer()

    def hideEvent(self, event):
        self.motion.settle()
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
