"""Install a per-user Windows launcher and supervise isolated Spotlight builds.

Only this maintenance process contacts GitHub. The HUD runs in a separate
process and communicates readiness and idle restart via empty marker files.
"""

from __future__ import annotations

import argparse
from contextlib import suppress
import io
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".taskdive/spotlight"
REPO = "ithyaash3090/TaskDive-AI-Agent-Hackathon-2026"
WORKFLOW = "main-integration.yml"
RUNS = (
    f"https://api.github.com/repos/{REPO}/actions/workflows/{WORKFLOW}/runs"
    "?branch=main&event=push&status=success&per_page=1"
)
POLL_SECONDS = 300
RELOAD = 42
MAX_ARCHIVE = 24 * 1024 * 1024
SHA = re.compile("[0-9a-f]{40}")
LAUNCH_ARGS = r"-I scripts\spotlight_launcher.py"


def install_shortcut(remove=False):
    from comtypes.client import CreateObject

    shell = CreateObject("WScript.Shell", dynamic=True)
    link = Path(shell.SpecialFolders("Startup")) / "TaskDive Spotlight.lnk"
    shortcut = shell.CreateShortcut(str(link))
    host = ROOT / ".venv/Scripts/TaskDive.exe"
    if link.exists() and (
        Path(shortcut.TargetPath) not in (host, host.with_name("pythonw.exe"))
        or shortcut.Arguments not in (LAUNCH_ARGS, "-m taskdive.hud --background")
    ):
        raise RuntimeError(
            f"Different installation at {link}. Remove it from its original folder first."
        )
    if remove:
        link.unlink(missing_ok=True)
        return
    if not host.is_file():
        raise FileNotFoundError(host)
    shortcut.TargetPath = str(host)
    shortcut.IconLocation = f"{host},0"
    shortcut.WorkingDirectory = str(ROOT)
    shortcut.Arguments = LAUNCH_ARGS
    shortcut.Description = (
        "TaskDive Hybrid - Ctrl+Space - updates from GitHub main"
    )
    shortcut.Save()


def download(url):
    request = urllib.request.Request(url, headers={"User-Agent": "TaskDive-Spotlight"})
    with urllib.request.urlopen(request, timeout=20) as response:
        if response.geturl() != url:
            raise ValueError("Unexpected update redirect")
        data = response.read(MAX_ARCHIVE + 1)
    if len(data) > MAX_ARCHIVE:
        raise ValueError("Oversized response")
    return data


def latest():
    run = json.loads(download(RUNS))["workflow_runs"][0]
    sha = run["head_sha"]
    if not (
        run["head_repository"]["full_name"] == REPO
        and run["path"] == f".github/workflows/{WORKFLOW}"
        and run["head_branch"] == "main"
        and run["event"] == "push"
        and run["conclusion"] == "success"
        and SHA.fullmatch(sha)
        and type(run["run_number"]) is int
    ):
        raise ValueError("Unexpected GitHub workflow result")
    return run["run_number"], sha


def unpack(data, sha, destination):
    """Only copy runtime files from this exact commit into a new directory."""
    if not SHA.fullmatch(sha):
        raise ValueError("Invalid revision")
    prefix = f"{REPO.split('/')[1]}-{sha}/"
    remaining = MAX_ARCHIVE
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for item in archive.infolist():
            if item.is_dir() or not item.filename.startswith(prefix + "taskdive/"):
                continue
            name = item.filename[len(prefix) :]
            if not re.fullmatch(r"taskdive/(?:[\w-]+/)*[\w-]+\.(?:py|json|qss)", name):
                raise ValueError("Unexpected runtime path")
            target = destination / name
            remaining -= item.file_size
            if remaining < 0 or target.is_reserved():
                raise ValueError("Invalid runtime archive")
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("xb") as stream:
                stream.write(archive.read(item))
    if not (destination / "taskdive/hud/__main__.py").is_file():
        raise ValueError("Missing HUD")


def child_args(version, *args):
    return [
        sys.executable,
        "-I",
        str(Path(__file__).resolve()),
        "--worker",
        version,
        *args,
    ]


def stage(sha):
    target = CACHE / sha
    if not target.exists():
        data = download(f"https://codeload.github.com/{REPO}/zip/{sha}")
        with tempfile.TemporaryDirectory(dir=CACHE) as temp:
            build = Path(temp) / "runtime"
            unpack(data, sha, build)
            build.rename(target)
    subprocess.run(child_args(sha, "--check"), check=True, timeout=90)


def current():
    try:
        number, sha = (CACHE / "current").read_text().split()
        if SHA.fullmatch(sha) and (CACHE / sha / "taskdive/__init__.py").is_file():
            return int(number), sha
    except (OSError, ValueError):
        pass
    return 0, "bundled"


def remember(number, sha):
    pending = CACHE / "current.tmp"
    pending.write_text(f"{number} {sha}")
    pending.replace(CACHE / "current")


def supervisor():
    from PyQt5.QtCore import QLockFile

    lock = QLockFile(str(CACHE / "launcher.lock"))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        return 0
    working = candidate = current()
    rejected = None
    while True:
        with tempfile.TemporaryDirectory(dir=CACHE) as temp:
            ready = Path(temp) / "ready"
            child = subprocess.Popen(child_args(candidate[1], "--signals", temp))
            deadline = time.monotonic() + 120
            while not ready.exists() and child.poll() is None:
                if time.monotonic() >= deadline:
                    child.terminate()
                    child.wait(timeout=10)
                    break
                with suppress(subprocess.TimeoutExpired):
                    child.wait(timeout=0.25)
            if not ready.exists():
                if child.returncode == 0 or candidate[1] == "bundled":
                    return child.returncode
                logging.error("Startup failed for %s", candidate[1])
                rejected = candidate[1]
                if candidate == working:
                    working = (0, "bundled")
                    (CACHE / "current").unlink(missing_ok=True)
                candidate = working
                continue
            working = candidate
            if working[0]:
                remember(*working)
            logging.info("Running %s", working[1])
            while child.poll() is None:
                if not (CACHE / "offline").exists() and candidate == working:
                    try:
                        number, sha = latest()
                        if number > working[0] and sha not in (working[1], rejected):
                            stage(sha)
                            ready.with_name("restart").touch()
                            candidate = number, sha
                    except Exception as exc:
                        logging.warning("Update deferred: %s", exc)
                try:
                    child.wait(timeout=POLL_SECONDS)
                except subprocess.TimeoutExpired:
                    continue
            if child.returncode != RELOAD or candidate == working:
                return child.returncode


def worker(version, signals, check):
    if version != "bundled" and not SHA.fullmatch(version):
        raise ValueError("Invalid revision")
    source = ROOT if version == "bundled" else CACHE / version
    sys.path.insert(0, str(source))
    os.environ["TASKDIVE_STATE_DIR"] = str(ROOT / ".taskdive")
    from taskdive.hud import __main__ as hud

    if not hud.local_models_available():
        raise RuntimeError("Hybrid model files missing. Run Setup-Spotlight.cmd.")
    if check:
        import inspect
        from taskdive.agents.intent_model import load_intents
        from taskdive.hud.desktop import DesktopRunner  # noqa: F401
        from taskdive.hud.spotlight import Spotlight  # noqa: F401

        if (
            "on_ready" not in inspect.signature(hud.main).parameters
            or not load_intents().labels
        ):
            raise RuntimeError("Hybrid controller unavailable")
        return 0

    def ready(window):
        from PyQt5.QtCore import QTimer
        from PyQt5.QtWidgets import QApplication

        if window.tray is not None:
            window.tray.setToolTip(f"TaskDive Hybrid · Ctrl+Space · {version[:8]}")
        (signals / "ready").touch()

        def restart_when_idle():
            if (signals / "restart").exists() and idle(window):
                QApplication.exit(RELOAD)

        timer = QTimer(window)
        timer.timeout.connect(restart_when_idle)
        timer.start(1000)

    return hud.main(["--background"], on_ready=ready)


def idle(window):
    return not (
        window.isVisible()
        or window.session.active
        or window.session.pending
        or window.command.text()
        or window.controller.input_lock.locked()
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--worker")
    parser.add_argument("--signals", type=Path)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--remove", action="store_true")
    args = parser.parse_args(argv)
    os.chdir(ROOT)
    if args.install or args.remove:
        install_shortcut(remove=args.remove)
        return 0
    if args.worker:
        return worker(args.worker, args.signals, args.check)
    CACHE.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(
        filename=CACHE / "updates.log",
        level=logging.INFO,
        format="%(asctime)s %(message)s",
    )
    return supervisor()


if __name__ == "__main__":
    sys.exit(main())
