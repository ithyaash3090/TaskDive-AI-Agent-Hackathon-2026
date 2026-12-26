"""Launch the standalone TaskDive HUD simulation with python -m taskdive.hud."""

import argparse
import sys

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QApplication

from taskdive import InMemoryEventBus

from .demo import DemoRun
from .receipt import SampleReceipt
from .session import HudSession
from .spotlight import Spotlight


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--no-hotkey", action="store_true", help="Leave Ctrl+Space free"
    )
    args = parser.parse_args()
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication([sys.argv[0]])
    session = HudSession(InMemoryEventBus())
    window = Spotlight(session, demo=True)
    DemoRun(session, SampleReceipt(window))  # Owned by the session.
    window.present()
    if not args.no_hotkey:
        window.enable_hotkey()
    app.aboutToQuit.connect(window.hotkey.release)
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
