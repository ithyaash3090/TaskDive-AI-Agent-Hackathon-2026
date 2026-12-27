"""Launch TaskDive with the Windows controller, vision agent or offline demo."""

from __future__ import annotations

import argparse
import os
import sys
import threading
from pathlib import Path

from taskdive.agents.app_launcher import warm_app_discovery_cache

# Installed tray launchers still check hud.MODEL before switching runtimes.
from taskdive.agents.desktop_plan import MODEL as MODEL
from taskdive.config import VLMConfig
from taskdive.enclave.enclave import RapidOCRAdapter
from taskdive.graph import LlamaServerRunner
from taskdive.hud.live import local_models_available, probe_local_vlm, resolve_hud_vlm_config


def resolve_hud_mode(
    *,
    force_live: bool = False,
    force_demo: bool = False,
    desktop_available: bool = False,
    config: VLMConfig | None = None,
) -> str:
    """Prefer explicit modes, then the Windows controller, vision agent and demo."""
    if force_demo:
        return "demo"
    if force_live:
        return "live"
    if desktop_available:
        return "desktop"
    if probe_local_vlm(config) or local_models_available(config):
        return "live"
    return "demo"


def _prewarm_ocr_before_qt() -> RapidOCRAdapter | None:
    """Load RapidOCR/ONNXRuntime before PyQt5 to avoid Windows CRT DLL conflicts."""
    try:
        adapter = RapidOCRAdapter()
        adapter._get_engine()
        return adapter
    except Exception:
        return None


def main(argv: list[str] | None = None, *, on_ready=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--desktop", action="store_true", help="Use the local library NLP controller"
    )
    mode_group.add_argument(
        "--background",
        action="store_true",
        help="Keep TaskDive in the system tray until Ctrl+Space",
    )
    mode_group.add_argument(
        "--live",
        action="store_true",
        help="Run real desktop agent via local llama-server (auto-starts if needed)",
    )
    mode_group.add_argument(
        "--demo",
        action="store_true",
        help="Run offline Phase 1/2 simulated invoice HUD without desktop actions",
    )
    parser.add_argument(
        "--no-hotkey", action="store_true", help="Leave Ctrl+Space free"
    )
    args = parser.parse_args(argv)
    if args.background and args.no_hotkey:
        parser.error("--background requires the Ctrl+Space hotkey.")
    if (args.desktop or args.background) and sys.platform != "win32":
        parser.error("Desktop control requires Windows. Use --demo for the simulation.")

    desktop = args.desktop or args.background or (
        sys.platform == "win32" and not args.live
    )
    cfg = None if desktop or args.demo else resolve_hud_vlm_config()
    mode = resolve_hud_mode(
        force_live=args.live,
        force_demo=args.demo,
        desktop_available=desktop,
        config=cfg,
    )

    # An explicit desktop session must work without probing port 8080 or loading OCR.
    hybrid = mode == "desktop" and not args.desktop and (
        probe_local_vlm(cfg) or local_models_available(cfg)
    )
    prewarmed_ocr = _prewarm_ocr_before_qt() if mode == "live" or hybrid else None

    owned_runner: LlamaServerRunner | None = None
    if mode == "live" and not probe_local_vlm(cfg):
        if not local_models_available(cfg):
            print(
                "Error: --live requires llama-server and local Qwen3-VL-4B weights.\n"
                "Run: python scripts/setup_laptop.py --all --dev",
                file=sys.stderr,
            )
            return 1
        print("Starting local llama-server in the background...")
        owned_runner = LlamaServerRunner(cfg)
        owned_runner.start(wait_ready=True, timeout_seconds=45.0)
        print(f"Local llama-server ready at {cfg.base_url}")

    # Import PyQt5 strictly after ONNXRuntime pre-warming.
    import PyQt5
    from PyQt5.QtCore import QLockFile, QStandardPaths, Qt
    from PyQt5.QtWidgets import QApplication

    from taskdive import InMemoryEventBus
    from taskdive.hud.demo import DemoRun
    from taskdive.hud.live import LiveHudRunner
    from taskdive.hud.receipt import SampleReceipt
    from taskdive.hud.session import HudSession
    from taskdive.hud.spotlight import Spotlight

    plugins = Path(PyQt5.__file__).parent / "Qt5" / "plugins" / "platforms"
    if plugins.is_dir():
        os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugins)
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    if sys.platform == "win32":
        # Give Explorer a stable identity before Qt creates any native windows.
        import ctypes

        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(
            "TaskDive.Desktop.Spotlight"
        )
    app = QApplication([sys.argv[0]])
    app.setApplicationName("TaskDive")
    app.setApplicationDisplayName("TaskDive")
    if args.background:
        # Keep the lock alive for the event loop. A second sign-in launch
        # should not open another bar or compete for the global shortcut.
        directory = Path(QStandardPaths.writableLocation(QStandardPaths.TempLocation))
        lock = QLockFile(str(directory / "taskdive-spotlight.lock"))
        lock.setStaleLockTime(0)
        if not lock.tryLock(0):
            if lock.error() == QLockFile.LockFailedError:
                return 0
            print("Unable to lock the TaskDive instance.", file=sys.stderr)
            return 1
    session = HudSession(InMemoryEventBus())

    live_runner = None
    if mode == "desktop":
        from taskdive.hud.desktop import DesktopRunner

        threading.Thread(target=warm_app_discovery_cache, daemon=True).start()
        window = Spotlight(session, live=True)
        if hybrid:
            print("Launching TaskDive in HYBRID mode (Local NLP + Qwen3-VL-4B Vision).")
            live_runner = LiveHudRunner(
                session,
                window,
                config=cfg,
                ocr_fn=prewarmed_ocr,
                connect_session=False,
                auto_start_vlm=True,
            )
            window.controller = DesktopRunner(window, vision_fallback=live_runner)
        else:
            print("Launching TaskDive with the local library NLP controller.")
            window.controller = DesktopRunner(window)
        app.aboutToQuit.connect(window.controller.cancel)
    elif mode == "demo":
        print("Launching TaskDive in --demo simulation mode (no desktop actions).")
        window = Spotlight(session, demo=True)
        DemoRun(session, SampleReceipt(window))
    else:
        print(f"Launching TaskDive in LIVE desktop mode ({cfg.base_url}).")
        window = Spotlight(session, demo=False)
        live_runner = LiveHudRunner(
            session, window, config=cfg, ocr_fn=prewarmed_ocr
        )

    if mode != "demo":
        import sqlite3

        from taskdive.hud.workflows import WorkflowLink, open_workflows, state_dir

        try:
            window.workflow_link = WorkflowLink(window, state_dir())
            window.enable_workflows(open_workflows)
            app.aboutToQuit.connect(window.workflow_link.close)
        except (OSError, sqlite3.Error):
            print("Workflows unavailable. Check the local data folder.", file=sys.stderr)
    if not args.no_hotkey:
        window.enable_hotkey()
    if args.background and window.hotkey.hwnd:
        window.enable_tray()
    else:
        # Keep a usable window if another application owns Ctrl+Space.
        window.present()

    def _cleanup() -> None:
        window.hotkey.release()
        if live_runner is not None:
            live_runner.close()
        if owned_runner is not None:
            owned_runner.stop()

    app.aboutToQuit.connect(_cleanup)
    if on_ready is not None:
        on_ready(window)
    return app.exec_()


if __name__ == "__main__":
    if (
        sys.platform == "win32"
        and sys.argv[1:] == ["--background"]
        and local_models_available()
    ):
        from scripts.spotlight_launcher import main as launch_tray

        sys.exit(launch_tray([]))
    sys.exit(main())
