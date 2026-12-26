"""Approval edits and outlines share a single snapshot of the queued action."""

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest

from taskdive import AgentState, EventTopic
from tests.native.test_approval import decisions, publish, step


@pytest.mark.parametrize(
    "text",
    [
        "",
        "Lost [EMAIL_1]",
        "Reordered [EMAIL_1] [INVOICE_ID_1]",
        "Extra [INVOICE_ID_1] [EMAIL_1] [EMAIL_2]",
        "Exposed [INVOICE_ID_1] [EMAIL_1] alice@example.test",
        "Bad [INVOICE_ID_1] [EMAIL_1] \u202e",
        "x" * 501 + " [INVOICE_ID_1] [EMAIL_1]",
    ],
)
def test_invalid_edit_stays_local(hud, qt, text):
    hud.session.start("Send")
    publish(hud, qt, step=step())
    pill = hud.pill
    pill.edit.click()
    assert pill.drawer.isVisible() and not pill.accept.isEnabled()
    pill.body.setPlainText(text)
    assert pill.warning.isVisible()
    assert pill.counter.text() == f"{len(text)} / 500"
    assert not pill.accept.isEnabled()
    QTest.keyClick(pill.body, Qt.Key_Return, Qt.ControlModifier)
    assert not decisions(hud)
    pill.edit.click()
    assert pill.body.isReadOnly() and not pill.drawer.isVisible()
    assert pill.body.toPlainText() == step()["sanitized_payload"]
    assert pill.accept.isEnabled() and not decisions(hud)


def test_ctrl_enter_only_submits_changed_text_for_reapproval(hud, qt):
    hud.session.start("Send")
    request = publish(hud, qt, step=step())
    pill = hud.pill
    pill.edit.click()
    hud.session.resolve(request.event_id, edited=pill.body.toPlainText())
    assert not decisions(hud)
    pill.body.setPlainText("Reminder for [INVOICE_ID_1] to [EMAIL_1]")
    assert pill.accept.isEnabled()
    QTest.keyClick(pill.body, Qt.Key_Return, Qt.ControlModifier)
    (decision,) = decisions(hud)
    assert decision["requires_reapproval"] and not decision["approved"]
    assert not hud.overlay.isVisible()
    publish(hud, qt, step=step() | {"sanitized_payload": decision["edited_payload"]})
    QTest.keyClick(pill, Qt.Key_Return, Qt.ControlModifier)
    assert len(decisions(hud)) == 1
    assert hud.overlay.pinned and not pill.editing
    pill.accept.click()
    assert not hud.overlay.isVisible()
    assert decisions(hud)[1]["approved"]


def test_outline_tracks_only_the_current_review(hud, qt):
    hud.session.start("Send")
    previous = step()["target"]
    previous["bounds"]["y"] = 25
    publish(hud, qt, EventTopic.TARGET_GROUNDED, target=previous)
    overlay = hud.overlay
    old = overlay.geometry()
    assert overlay.expiry.isActive()
    publish(hud, qt, step=step())
    assert overlay.geometry() != old
    assert overlay.isVisible() and overlay.pinned and not overlay.expiry.isActive()
    assert overlay.label == "Approval  ·  UIA  ·  98%"
    hud.pill.edit.click()
    hud.pill.body.setPlainText("Unsaved changes")
    hud.hide()
    assert not overlay.isVisible()
    hud.present()
    assert overlay.pinned and hud.pill.editing
    publish(hud, qt, step=step() | {"target": previous})
    assert not hud.pill.editing
    assert hud.pill.body.toPlainText() == step()["sanitized_payload"]
    assert overlay.mapToGlobal(overlay.outline.center()).y() < 100
    publish(hud, qt, EventTopic.TARGET_GROUNDED, target=step()["target"])
    assert not overlay.isVisible() and not decisions(hud)
    assert hud.session.state == AgentState.FAILED


def test_offscreen_review_never_leaves_old_target_pinned(hud, qt):
    hud.session.start("Send")
    publish(hud, qt, step=step())
    moved = step()
    moved["target"]["bounds"]["x"] = 10**9
    publish(hud, qt, step=moved)
    assert hud.pill.isVisible() and not hud.overlay.isVisible()
    hud.pill.abort.click()
    assert decisions(hud)[0]["approved"] is False


def test_compact_pill_keeps_controls_in_bounds(hud, qt):
    hud.setFixedWidth(400)
    hud.session.start("Send")
    publish(hud, qt, step=step())
    pill = hud.pill
    assert hud.compact
    keycaps = pill.findChildren(type(pill.approve_key), "shortcutKey")
    assert {key.text() for key in keycaps if key.isVisible()} == {"Enter", "Esc", "E"}
    assert pill.approve_hint.text() == "approves"
    pill.edit.click()
    qt.processEvents()
    assert pill.isVisible() and not pill.body.isReadOnly()
    assert pill.rect().contains(pill.accept.geometry())
    assert pill.rect().contains(pill.abort.geometry())
    assert {key.text() for key in keycaps if key.isVisible()} == {"Ctrl+Enter", "Esc"}
    assert pill.approve_hint.text() == "requests review"
    assert all(pill.rect().contains(key.geometry()) for key in keycaps if key.isVisible())
