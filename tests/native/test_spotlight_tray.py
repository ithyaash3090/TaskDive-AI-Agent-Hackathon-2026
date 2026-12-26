"""Exercise tray dismissal and shortcut routing without reserving real keys."""

from ctypes import addressof, wintypes
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PyQt5.QtCore import QEvent, QPointF, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtTest import QSignalSpy, QTest
from PyQt5.QtWidgets import QApplication, QSystemTrayIcon

from taskdive import AgentState
from taskdive.hud import __main__ as launcher
from taskdive.hud import hotkey, spotlight


@pytest.fixture
def resident(hud, monkeypatch):
    user32 = Mock()
    monkeypatch.setattr(hotkey, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(
        hotkey, "ctypes", SimpleNamespace(windll=SimpleNamespace(user32=user32))
    )
    monkeypatch.setattr(QSystemTrayIcon, "show", lambda self: None)
    hud.hide()
    assert hud.hotkey.register(hud)
    user32.RegisterHotKey.assert_called_once_with(
        hud.hotkey.hwnd,
        hotkey.HOTKEY_ID,
        hotkey.MOD_CONTROL | hotkey.MOD_NOREPEAT,
        hotkey.VK_SPACE,
    )
    hud.enable_tray()
    try:
        yield hud, user32
    finally:
        # Release the fake HWND before monkeypatch restores the host ctypes.
        hud.tray = None
        hud.hotkey.release()


def send_shortcut(window):
    msg = wintypes.MSG(message=hotkey.WM_HOTKEY, wParam=hotkey.HOTKEY_ID)
    assert window.nativeEvent(b"windows_generic_MSG", addressof(msg)) == (True, 0)


def test_idle_timeout_preserves_shortcut_and_draft(resident):
    window, user32 = resident
    timer = window.idle_timer
    assert not timer.isActive()
    send_shortcut(window)
    assert timer.isActive() and timer.interval() == 30_000
    assert timer.isSingleShot() and timer.timerType() == Qt.PreciseTimer
    window.command.setText("draft")
    timeout = QSignalSpy(timer.timeout)
    timer.start(20)
    assert timeout.wait(1000)
    assert not window.isVisible() and not timer.isActive()
    user32.UnregisterHotKey.assert_not_called()
    send_shortcut(window)
    assert window.isVisible() and window.command.text() == "draft"
    assert timer.isActive() and timer.interval() == 30_000


def test_standalone_timeout_closes_without_leaving_an_inaccessible_window(hud):
    hud.session.close = Mock(wraps=hud.session.close)
    hud.idle_timer.timeout.emit()
    assert hud.isHidden() and not hud.idle_timer.isActive()
    hud.session.close.assert_called_once()


def test_idle_timeout_resets_only_for_activity(resident, qt):
    window, _ = resident
    send_shortcut(window)
    timer = window.idle_timer
    timer.start(1000)
    window.refresh()
    assert timer.interval() == 1000
    QTest.keyClick(window.command, Qt.Key_A)
    assert timer.interval() == 30_000
    timer.start(1000)
    QTest.mouseClick(window.title, Qt.LeftButton)
    assert timer.interval() == 30_000
    timer.start(1000)
    assert window.command.hasMouseTracking()
    qt.sendEvent(
        window.command,
        QMouseEvent(
            QEvent.MouseMove, QPointF(10, 5), Qt.NoButton, Qt.NoButton, Qt.NoModifier
        ),
    )
    assert timer.interval() == 30_000
    timer.start(1000)
    window.present()
    assert timer.interval() == 30_000
    window.hide()
    assert not timer.isActive()


def test_shortcut_reopens_after_dismissal(resident, qt):
    window, user32 = resident
    assert not window.isVisible()
    send_shortcut(window)
    qt.processEvents()
    assert window.isVisible()
    window.command.setText("unsent text")
    window.close_button.click()
    assert not window.isVisible()
    assert not window.command.text()
    user32.UnregisterHotKey.assert_not_called()
    send_shortcut(window)
    assert window.isVisible()
    assert window.focusWidget() is window.command


def test_tray_show_interrupt_and_quit(resident, monkeypatch):
    window, user32 = resident
    quit_app = Mock()
    monkeypatch.setattr(QApplication, "quit", quit_app)
    window.tray.activated.emit(spotlight.QSystemTrayIcon.Trigger)
    assert window.isVisible()
    window.session.start("test")
    window.close()
    assert window.session.state == AgentState.INTERRUPTED
    window.tray.contextMenu().actions()[-1].trigger()
    user32.UnregisterHotKey.assert_called_once()
    assert window.hotkey.hwnd is None
    quit_app.assert_called_once()


@pytest.mark.parametrize("option", ["--no-hotkey", "--demo", "--live"])
def test_incompatible_background_options(option):
    with pytest.raises(SystemExit) as error:
        launcher.main(["--background", option])
    assert error.value.code == 2
