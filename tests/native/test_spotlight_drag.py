"""Exercise the frameless header without moving the desktop mouse."""

from unittest.mock import Mock

from PyQt5.QtCore import QEvent, QPoint, QPointF, QRect, Qt
from PyQt5.QtGui import QMouseEvent
from PyQt5.QtTest import QTest

from taskdive.hud import spotlight
from taskdive.hud.styles.appearance import DARK, LIGHT


def drag(qt, widget, delta, button=Qt.LeftButton):
    start = widget.mapToGlobal(widget.rect().center())
    for kind, position, pressed, held in (
        (QEvent.MouseButtonPress, start, button, button),
        (QEvent.MouseMove, start + delta, Qt.NoButton, button),
        (QEvent.MouseButtonRelease, start + delta, button, Qt.NoButton),
    ):
        qt.sendEvent(
            widget,
            QMouseEvent(
                kind,
                QPointF(widget.mapFromGlobal(position)),
                QPointF(position),
                pressed,
                held,
                Qt.NoModifier,
            ),
        )
    qt.processEvents()


def test_header_drag_preserves_draft_and_reopens_in_place(hud, qt):
    hud.command.setText("unsent draft")
    hud.command.setSelection(0, 6)
    home = hud.pos()
    assert hud.childAt(hud.mark.mapTo(hud, hud.mark.rect().center())) is hud.header
    assert hud.childAt(hud.title.mapTo(hud, hud.title.rect().center())) is hud.header
    drag(qt, hud.header, QPoint(0, 35))
    assert hud.pos() == home + QPoint(0, 35)
    assert hud.header.cursor().shape() == Qt.OpenHandCursor
    assert hud.command.selectedText() == "unsent"
    assert not hud.session.active
    hud.hide()
    hud.present()
    assert hud.pos() == home + QPoint(0, 35)
    assert hud.command.text() == "unsent draft"


def test_drag_stays_reachable_and_overrides_temporary_overlay_move(hud, qt):
    area = hud.screen().availableGeometry()
    hud.overlay.home = hud.pos()
    drag(qt, hud.header, QPoint(10000, 10000))
    hud.overlay.clear()
    assert hud.geometry().bottomRight() == area.bottomRight()
    height = hud.height()
    hud.setFixedHeight(height + 24)
    assert hud.geometry().bottom() == area.bottom()
    hud.setFixedHeight(height)
    assert hud.geometry().bottomRight() == area.bottomRight()
    drag(qt, hud.header, QPoint(-10000, -10000))
    assert hud.pos() == area.topLeft()


def test_placement_is_relative_to_each_screen_work_area(hud, qt):
    original = hud.screen()
    drag(qt, hud.header, QPoint(0, 25))
    first = hud.pos()
    other = Mock()
    other.name.return_value = "left"
    other.availableGeometry.return_value = QRect(-1600, 32, 1600, 900)
    hud.move(-1500, 152)
    hud._place_on(other, remember=True)
    hud._place_on(original)
    assert hud.pos() == first
    other.availableGeometry.return_value = QRect(-1280, 0, 1280, 800)
    hud._place_on(other)
    assert hud.pos() == QPoint(-1180, 120)


def test_drag_only_uses_left_button_on_header(hud, qt):
    home = hud.pos()
    drag(qt, hud.header, QPoint(0, 30), Qt.RightButton)
    drag(qt, hud.command, QPoint(0, 30))
    assert hud.pos() == home
    assert (
        hud.childAt(hud.close_button.mapTo(hud, hud.close_button.rect().center()))
        is hud.close_button
    )
    QTest.mousePress(hud.header, Qt.LeftButton)
    hud.hide()
    hud.present()
    assert hud.header.cursor().shape() == Qt.OpenHandCursor
    QTest.mouseRelease(hud.header, Qt.LeftButton)
    assert hud.pos() == home


def test_idle_edge_follows_theme_and_clips_all_four_corners(hud, qt, monkeypatch):
    for colors in (LIGHT, DARK):
        monkeypatch.setattr(spotlight, "system_colors", lambda: colors)
        hud.sync_appearance()
        qt.processEvents()
        rect = hud.rect()
        for corner in (
            rect.topLeft(),
            rect.topRight(),
            rect.bottomLeft(),
            rect.bottomRight(),
        ):
            assert not hud.mask().contains(corner)
        image = hud.grab().toImage()
        assert image.pixelColor(image.width() // 2, 0).name() == colors["line"]
        if colors is DARK:
            for x in range(image.width()):
                for y in (0, image.height() - 1):
                    assert image.pixelColor(x, y).lightness() < 100
