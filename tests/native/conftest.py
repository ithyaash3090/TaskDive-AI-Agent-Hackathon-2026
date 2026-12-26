"""Keep automated widget checks isolated from the operator's desktop."""

import os
from pathlib import Path

import PyQt5
import pytest
from PyQt5.QtWidgets import QApplication

from taskdive import InMemoryEventBus
from taskdive.hud.session import HudSession
from taskdive.hud.spotlight import Spotlight


@pytest.fixture(scope="session")
def qt(pytestconfig):
    # Resolve the platform directory from the installed wheel, independent of
    # the runner's system Qt, OpenCV plugin path, or executable prefix.
    root = Path(PyQt5.__file__).resolve().parent
    platforms = next(root.glob("Qt*/plugins/platforms"), None)
    assert platforms, f"Missing Qt platform plugins under {root}"
    backend = "minimal" if any(platforms.glob("*minimal.*")) else "offscreen"
    # Keep startup diagnostics visible even if Qt aborts before pytest can report.
    capture = pytestconfig.pluginmanager.getplugin("capturemanager")
    with capture.global_and_fixture_disabled():
        return QApplication.instance() or QApplication(
            [
                "tests",
                "-platformpluginpath",
                str(platforms),
                "-platform",
                os.getenv("TASKDIVE_TEST_QPA", backend),
            ]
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
