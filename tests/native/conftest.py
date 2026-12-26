"""Keep automated widget checks isolated from the operator's desktop."""

import os

import pytest
from PyQt5.QtWidgets import QApplication

from taskdive import InMemoryEventBus
from taskdive.hud.session import HudSession
from taskdive.hud.spotlight import Spotlight


@pytest.fixture(scope="session")
def qt(pytestconfig):
    # The minimal backend avoids a display server and the offscreen GL dependency.
    # Keep startup diagnostics visible even if Qt aborts before pytest can report.
    capture = pytestconfig.pluginmanager.getplugin("capturemanager")
    with capture.global_and_fixture_disabled():
        return QApplication.instance() or QApplication(
            ["tests", "-platform", os.getenv("TASKDIVE_TEST_QPA", "minimal")]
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
