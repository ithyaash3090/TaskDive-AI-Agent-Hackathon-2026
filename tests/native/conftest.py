"""Keep automated widget checks isolated from the operator's desktop."""

import os

import pytest
from PyQt5.QtWidgets import QApplication

from taskdive import InMemoryEventBus
from taskdive.hud.session import HudSession
from taskdive.hud.spotlight import Spotlight


@pytest.fixture(scope="session")
def qt():
    return QApplication.instance() or QApplication(
        ["tests", "-platform", os.getenv("TASKDIVE_TEST_QPA", "offscreen")]
    )


@pytest.fixture
def hud(qt):
    widget = Spotlight(HudSession(InMemoryEventBus()))
    widget.present()
    qt.processEvents()
    yield widget
    widget.close()
    widget.deleteLater()
    qt.processEvents()
