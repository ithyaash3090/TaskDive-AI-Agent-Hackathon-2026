"""Exercise managed Spotlight installs and update handoff without network or OS changes."""

import hashlib
import io
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
import zipfile

import pytest

from scripts import setup_laptop
from scripts import spotlight_launcher as launcher

REV = "a" * 40


def test_runtime_keeps_legacy_tray_model_check():
    from taskdive.agents.desktop_plan import MODEL
    from taskdive.hud import __main__ as hud

    assert hud.MODEL == MODEL


def test_latest_only_accepts_passing_main_pushes(monkeypatch):
    run = dict(
        head_repository={"full_name": launcher.REPO},
        head_sha=REV,
        path=".github/workflows/main-integration.yml",
        head_branch="main",
        event="push",
        conclusion="success",
        run_number=73,
    )
    monkeypatch.setattr(
        launcher, "download", lambda url: json.dumps({"workflow_runs": [run]})
    )
    assert launcher.latest() == (73, REV)
    for field, bad in dict(
        head_sha="../bad",
        head_branch="dev",
        event="pull_request",
        conclusion="failure",
        head_repository={"full_name": "fork/repo"},
    ).items():
        original = run[field]
        run[field] = bad
        with pytest.raises(ValueError):
            launcher.latest()
        run[field] = original


def archive(extra):
    data = io.BytesIO()
    prefix = f"{launcher.REPO.split('/')[1]}-{REV}/"
    with zipfile.ZipFile(data, "w") as f:
        for filename in ("taskdive/hud/__main__.py", "taskdive/__init__.py", extra):
            f.writestr(prefix + filename, "example")
    return data.getvalue()


def test_only_stage_runtime_after_preflight(tmp_path, monkeypatch):
    monkeypatch.setattr(launcher, "CACHE", tmp_path)
    monkeypatch.setattr(launcher, "download", lambda url: archive("scripts/example.py"))
    preflight = Mock()
    monkeypatch.setattr(launcher.subprocess, "run", preflight)
    launcher.stage(REV)
    assert preflight.call_args.args[0][-2:] == [REV, "--check"]
    assert (tmp_path / REV / "taskdive/hud/__main__.py").is_file()
    assert not (tmp_path / REV / "scripts").exists()
    assert launcher.current() == (0, "bundled")
    launcher.remember(5, REV)
    assert launcher.current() == (5, REV)


@pytest.mark.parametrize(
    "path", ["taskdive/../../escape.py", "taskdive/test.exe", r"taskdive/a\..\.env"]
)
def test_unsafe_paths_rejected(tmp_path, path):
    with pytest.raises(ValueError):
        launcher.unpack(archive(path), REV, tmp_path / "build")


@pytest.mark.parametrize(
    "blocker", ["visible", "active", "pending", "text", "input", "none"]
)
def test_updates_wait_until_idle(blocker):
    hud = SimpleNamespace(
        isVisible=lambda: blocker == "visible",
        session=SimpleNamespace(
            active=blocker == "active", pending=blocker == "pending"
        ),
        command=SimpleNamespace(text=lambda: "draft" if blocker == "text" else ""),
        controller=SimpleNamespace(
            input_lock=SimpleNamespace(locked=lambda: blocker == "input")
        ),
    )
    assert launcher.idle(hud) == (blocker == "none")


@pytest.mark.parametrize(
    "scenario", ["success", "offline", "failed-start", "failed-check", "network-error"]
)
def test_supervisor_handoff_and_quit(tmp_path, monkeypatch, scenario):
    monkeypatch.setattr(launcher, "CACHE", tmp_path)
    latest = Mock(return_value=(5, REV))
    if scenario == "network-error":
        latest.side_effect = OSError()
    if scenario == "offline":
        (tmp_path / "offline").touch()
    monkeypatch.setattr(launcher, "latest", latest)
    stage = Mock()
    if scenario == "failed-check":
        stage.side_effect = RuntimeError()
    monkeypatch.setattr(launcher, "stage", stage)
    started = []

    class Child:
        def __init__(self, args):
            self.signals = Path(args[-1])
            started.append(args[-3])
            self.returncode = None
            if started[-1] == REV and scenario == "failed-start":
                self.returncode = 1
            else:
                (self.signals / "ready").touch()

        def poll(self):
            return self.returncode

        def wait(self, timeout):
            self.returncode = (
                launcher.RELOAD if (self.signals / "restart").exists() else 0
            )
            return self.returncode

    monkeypatch.setattr(launcher.subprocess, "Popen", Child)
    assert launcher.supervisor() == 0
    if scenario == "success":
        assert started == ["bundled", REV]
        assert (tmp_path / "current").read_text() == f"5 {REV}"
    elif scenario == "failed-start":
        assert started == ["bundled", REV, "bundled"]
        assert not (tmp_path / "current").exists()
    else:
        assert started == ["bundled"]
    if scenario == "offline":
        latest.assert_not_called()


def test_vision_cache_works_offline_and_detects_damage(tmp_path, monkeypatch):
    monkeypatch.setattr(setup_laptop, "MODELS_DIR", tmp_path)
    paths = [
        tmp_path / name
        for name in (setup_laptop.MODEL_FILENAME, setup_laptop.MMPROJ_FILENAMES["q8"])
    ]
    for file in paths:
        file.write_bytes(b"model")
        monkeypatch.setitem(
            setup_laptop.VISION_SHA256, file.name, hashlib.sha256(b"model").hexdigest()
        )
    assert setup_laptop.download_qwen_vl_models("q8") == tuple(paths)
    paths[1].write_bytes(b"incomplete")
    with pytest.raises(RuntimeError, match="SHA-256"):
        setup_laptop.download_qwen_vl_models("q8", check_only=True)
