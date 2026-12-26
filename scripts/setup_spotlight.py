"""Set up and diagnose the Windows Spotlight controller on a new PC."""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import platform
import struct
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv/Scripts/python.exe"
sys.path.insert(0, str(ROOT))

from scripts import setup_laptop as setup  # noqa: E402

CPU_ARCHIVE = "https://github.com/ggml-org/llama.cpp/releases/download/b13721/llama-b13721-bin-win-cpu-x64.zip"
CPU_SHA256 = "70a96c31253011ed1950834ecb530e59a69054539a57d09ac87f83ca1ceea9a4"


def install_cpu_runtime() -> None:
    """Use a tested Windows build even as llama.cpp release defaults change."""
    print("Downloading the Windows x64 CPU version of llama-server (build 13721).")
    with urllib.request.urlopen(CPU_ARCHIVE, timeout=120) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != CPU_SHA256:
        raise RuntimeError("Unexpected SHA-256 for the CPU archive. Download stopped.")
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        archive.extractall(setup.LLAMA_BIN_DIR)


CHECKS = [
    ("Could you pull up notepad for me?", [("open", "notepad")]),
    ("Open Notepad and type Hello", [("open", "notepad"), ("type", "[TEXT_1]")]),
    ("What's eight plus twelve?", [("calculate", "8+12")]),
    ("Don't open calculator", []),
]


def check_planner() -> None:
    """Exercise actual local inference. Never instantiate a controller or dispatch input."""
    from taskdive.agents.desktop_plan import (
        NLP_CONFIG,
        DesktopError,
        compile_command,
        start_language_server,
    )
    from taskdive.enclave import PIIEnclave
    from taskdive.graph.vlm_client import LlamaServerClient

    print(
        f"Checking Qwen 3B on {NLP_CONFIG.base_url}. The first load can take a minute."
    )
    start_language_server()
    with LlamaServerClient(NLP_CONFIG) as client:
        for text, expected in CHECKS:
            enclave = PIIEnclave()
            try:
                result = compile_command(text, client, enclave)
                actions = [(step.action, step.value) for step in result.steps]
            except DesktopError:
                if expected:
                    raise
                actions = []
            finally:
                enclave.vault.clear()
            if actions != expected:
                raise RuntimeError(f"Unexpected plan for test '{text}': {actions}")
            print(f"PASS  {text}")


def check_desktop() -> None:
    import cv2
    import mss  # noqa: F401
    import pyautogui  # noqa: F401
    import uiautomation as auto
    from PyQt5.QtWidgets import QApplication  # noqa: F401

    from taskdive.agents.desktop_plan import DesktopError
    from taskdive.agents.windows_desktop import installed_program

    if not auto.GetRootControl():
        raise RuntimeError("Windows UI Automation is unavailable in this session.")
    print(f"Windows UI Automation and OpenCV {cv2.__version__} available.")
    for name in ("notepad", "calculator"):
        try:
            print(f"{name}: {installed_program(name)}")
        except DesktopError:
            print(
                f"WARNING  Could not find {name}. Check its installation or pin it to the taskbar."
            )


def run(check_only: bool) -> None:
    from taskdive.agents.intent_model import CORPUS, WEIGHTS, IntentModel, load_intents

    binary = setup.LLAMA_BIN_DIR / "llama-server.exe"
    if not binary.is_file() and not check_only:
        install_cpu_runtime()
    if not binary.is_file() and not setup.find_llama_server():
        raise RuntimeError("Missing llama-server. Run setup without --check.")
    print("Verifying Qwen 3B weights.")
    if check_only:
        setup.verify_nlp_model(setup.MODELS_DIR / setup.NLP_FILENAME)
    else:
        setup.download_nlp_model()
        IntentModel.train(CORPUS.read_bytes()).save(WEIGHTS)
    print("Verifying Qwen3-VL-4B and the vision projector.")
    setup.download_qwen_vl_models(
        setup.detect_host_profile().recommended_mmproj, check_only=check_only
    )
    print(f"Loaded {len(load_intents().labels)} intent classes.")
    check_planner()
    check_desktop()
    print("Spotlight is ready. No desktop actions were executed during the checks.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--no-startup", action="store_true", help="Skip tray launch and sign-in registration")
    parser.add_argument(
        "--check", action="store_true", help="Only verify an existing installation"
    )
    args = parser.parse_args()
    if (
        platform.system() != "Windows"
        or platform.machine().lower() not in {"amd64", "x86_64"}
        or struct.calcsize("P") != 8
    ):
        parser.error("Use 64-bit Python on Windows x64 for desktop control.")
    if sys.version_info < (3, 11):
        parser.error("Use Python 3.11 or later. Python 3.12 x64 is recommended.")
    os.chdir(ROOT)
    if Path(sys.executable).resolve() != PYTHON.resolve():
        if not PYTHON.is_file():
            if args.check:
                parser.error("Missing .venv. Run setup without --check first.")
            subprocess.run(
                [sys.executable, "-m", "venv", str(ROOT / ".venv")], check=True
            )
        return subprocess.call(
            [str(PYTHON), "-u", str(Path(__file__).resolve()), *sys.argv[1:]]
        )
    if not args.check:
        setup.install_python_requirements()
    run(args.check)
    if not args.check and not args.no_startup:
        setup.install_spotlight()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"Spotlight setup failed ({type(exc).__name__}): {exc}", file=sys.stderr)
        sys.exit(1)
