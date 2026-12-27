"""Regression coverage for the live Spotlight popup and its keyboard history."""

import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest

from taskdive import AgentState
from tests.native.test_live_controller import live_window, tools_window  # noqa: F401


def test_reopen_after_completed_task(tools_window, qt):  # noqa: F811
    tools, _, run = tools_window
    bar = tools.window
    initial = bar.height()
    run("Open Notepad")
    assert bar.session.state == AgentState.COMPLETED
    tools.section.toggle.click()
    bar.hide()
    bar.resize(bar.width(), initial + 300)
    bar.present()
    qt.processEvents()
    assert not tools.section.isVisible()
    assert bar.height() == initial
    assert bar.action.height() == bar.command.height()
    assert not bar.status.isVisible()
    assert bar.trail.text() == "Enter to run"


@pytest.mark.parametrize("reminder", [True, False])
def test_schedule_history(tools_window, reminder):  # noqa: F811
    tools, _, run = tools_window
    run("Open Notepad")
    section = tools.section
    section.toggle.click()
    if reminder:
        section.reminder.click()
    QTest.keyClick(section.text, Qt.Key_Up)
    assert section.text.text() == "Open Notepad"
    section.text.setText("Open Calculator")
    section.when.setText("in 30 minutes")
    section.repeat.setCurrentIndex(1)
    QTest.keyClick(section.when, Qt.Key_Return)
    assert section.reminder.isChecked() == reminder
    for field, expected in [
        (section.text, "Open Calculator"),
        (section.when, "in 30 minutes"),
    ]:
        field.setText("unfinished")
        QTest.keyClick(field, Qt.Key_Up)
        assert field.text() == expected
        QTest.keyClick(field, Qt.Key_Down)
        assert field.text() == "unfinished"
    assert len(tools.store.pending()) == 1
