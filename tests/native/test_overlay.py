import pytest
from PyQt5.QtCore import Qt, QRect

from taskdive import (
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    GroundSource,
    UIElementNode,
)
from taskdive.hud.overlay import badge_rect, logical_bounds


def ground(hud, qt, **payload):
    hud.session.bus.publish(
        ExecutionEvent(
            run_id=hud.session.run_id or "different-run",
            topic=EventTopic.TARGET_GROUNDED,
            source_agent="graph",
            payload=payload,
        )
    )
    qt.processEvents()


def target(source=GroundSource.UIA_FAST_PATH):
    return UIElementNode(
        element_id="sample",
        name="private",
        source=source,
        confidence=0.958,
        bounds=BoundingBox(x=20, y=50, width=90, height=24),
    )


def test_physical_pixels_round_outward_and_clip():
    desktop = QRect(1920, 0, 1200, 900)
    box = BoundingBox(x=1930, y=16, width=60, height=31)
    assert logical_bounds(box, desktop, 1.5) == QRect(1926, 10, 41, 22)
    box.x = 1910
    assert logical_bounds(box, desktop, 1) == QRect(1920, 16, 50, 31)
    box.x = 20000
    assert logical_bounds(box, desktop, 1.25).isEmpty()


@pytest.mark.parametrize("x,y", [(0, 0), (370, 0), (370, 280), (0, 280)])
def test_corner_badge_stays_on_screen(x, y):
    screen = QRect(0, 0, 400, 300)
    box = QRect(x, y, 30, 20)
    badge = badge_rect(box, screen, 128)
    assert screen.contains(badge)
    assert not box.intersects(badge)


@pytest.mark.parametrize(
    "source,name",
    [
        (GroundSource.UIA_FAST_PATH, "UIA"),
        (GroundSource.VLM_ROI_CROP, "Vision"),
        (GroundSource.EPISODIC_CACHE, "Recovery"),
    ],
)
def test_noninteractive_target_and_stop(hud, qt, source, name):
    hud.session.start("Inspect")
    ground(hud, qt, target=target(source).model_dump())
    overlay = hud.overlay
    assert overlay.isVisible()
    assert overlay.label == f"{name}  ·  96%"
    assert overlay.line_style == (
        Qt.DashLine if source == GroundSource.VLM_ROI_CROP else Qt.SolidLine
    )
    assert overlay.testAttribute(Qt.WA_TransparentForMouseEvents)
    assert overlay.testAttribute(Qt.WA_ShowWithoutActivating)
    assert overlay.windowFlags() & Qt.WindowTransparentForInput
    assert overlay.windowFlags() & Qt.WindowDoesNotAcceptFocus
    assert overlay.expiry.isActive()
    hud.session.interrupt()
    assert not overlay.isVisible()
    assert not overlay.expiry.isActive()


def test_invalid_target_replaces_stale_outline_and_restores_position(hud, qt):
    hud.session.start("Inspect")
    before = hud.pos()
    ground(hud, qt, target=target())
    assert hud.overlay.isVisible()
    ground(hud, qt, element_id="missing bounds")
    assert not hud.overlay.isVisible()
    assert hud.pos() == before
    ground(hud, qt, node=target())
    hud.overlay.expiry.timeout.emit()
    assert not hud.overlay.isVisible()
    hud.hide()
    ground(hud, qt, target=target())
    assert not hud.overlay.isVisible()


def test_no_overlay_for_offscreen_or_unknown_run(hud, qt):
    ground(hud, qt, target=target())
    assert not hud.overlay.isVisible()
    hud.session.start("Inspect")
    node = target()
    node.bounds.x = 10**12
    ground(hud, qt, target=node)
    assert not hud.overlay.isVisible()
