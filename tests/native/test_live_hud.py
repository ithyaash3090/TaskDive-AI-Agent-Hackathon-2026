"""Unit tests for LiveHudRunner and python -m taskdive.hud mode selection."""

from __future__ import annotations

import json
import time

import cv2
import httpx
import numpy as np

from taskdive import (
    AgentState,
    BoundingBox,
    GroundSource,
    UIElementNode,
    VLMConfig,
)
from taskdive.config import StorageConfig
from taskdive.graph import LlamaServerClient, UIATreeSnapshot, WindowGeometry
from taskdive.hud import __main__ as hud_main
from taskdive.hud.live import LiveHudRunner


class _FakeDesktopBackend:
    def __init__(self, frame: np.ndarray, launched_flag: dict[str, bool]) -> None:
        self.calls: list[tuple[str, object]] = []
        self._frame = frame
        self._launched = launched_flag

    def move_to(self, x: int, y: int, duration: float = 0.12) -> None:
        self.calls.append(("move_to", (x, y)))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.calls.append(("click", (x, y)))
        cv2.rectangle(self._frame, (20, 20), (140, 80), (40, 120, 80), -1)

    def write_text(self, text: str, interval: float = 0.01) -> None:
        self.calls.append(("write_text", text))

    def press_key(self, key: str) -> None:
        self.calls.append(("press_key", key))

    def hotkey(self, *keys: str) -> None:
        self.calls.append(("hotkey", keys))

    def scroll(
        self, clicks: int, x: int | None = None, y: int | None = None
    ) -> None:
        self.calls.append(("scroll", clicks))

    def launch_app(self, app_name: str) -> None:
        self.calls.append(("launch_app", app_name))
        self._launched["notepad"] = True
        cv2.rectangle(self._frame, (30, 30), (260, 200), (255, 255, 255), -1)


def test_resolve_hud_mode_prefers_live_when_available(monkeypatch) -> None:
    assert hud_main.resolve_hud_mode(force_demo=True) == "demo"
    assert hud_main.resolve_hud_mode(force_live=True) == "live"

    monkeypatch.setattr(hud_main, "probe_local_vlm", lambda _=None: True)
    monkeypatch.setattr(hud_main, "local_models_available", lambda _=None: False)
    assert hud_main.resolve_hud_mode() == "live"

    monkeypatch.setattr(hud_main, "probe_local_vlm", lambda _=None: False)
    monkeypatch.setattr(hud_main, "local_models_available", lambda _=None: False)
    assert hud_main.resolve_hud_mode() == "demo"


def test_live_hud_runner_executes_launch_and_reaches_completed(
    hud, qt, tmp_path
) -> None:
    frame = np.full((240, 320, 3), 210, dtype=np.uint8)
    state = {"notepad": False}
    backend = _FakeDesktopBackend(frame, state)

    def handler(_: httpx.Request) -> httpx.Response:
        steps = [
            {
                "intent": "Launch Notepad",
                "action_type": "launch",
                "target_element_id": "active_screen",
                "sanitized_payload": "notepad",
                "risk_tier": "REVERSIBLE_UI",
                "rationale": "Open Notepad cleanly",
            }
        ]
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"steps": steps})}}]}
        )

    def make_uia() -> UIATreeSnapshot:
        return UIATreeSnapshot(
            window=WindowGeometry(
                hwnd=2 if state["notepad"] else 1,
                title="Untitled - Notepad" if state["notepad"] else "Desktop",
                class_name="Notepad" if state["notepad"] else "Progman",
                bounds=BoundingBox(x=0, y=0, width=320, height=240),
            ),
            nodes=[
                UIElementNode(
                    element_id="active_screen",
                    name="Active Screen",
                    control_type="Window",
                    bounds=BoundingBox(x=0, y=0, width=320, height=240),
                    source=GroundSource.UIA_FAST_PATH,
                    window_title="Desktop",
                )
            ],
            build_time_ms=1.0,
        )

    storage = StorageConfig(
        data_dir=tmp_path,
        sqlite_path=tmp_path / "hud.sqlite3",
        traces_dir=tmp_path / "traces",
    )
    runner = LiveHudRunner(
        hud.session,
        hud,
        config=VLMConfig(),
        storage=storage,
        client_factory=lambda cfg: LlamaServerClient(
            cfg, transport=httpx.MockTransport(handler)
        ),
        frame_provider=lambda: frame,
        uia_provider=make_uia,
        backend=backend,
        ocr_fn=lambda _: [],
    )
    try:
        hud.session.start("open notepad")
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            qt.processEvents()
            if hud.session.state == AgentState.COMPLETED:
                break
            time.sleep(0.02)

        assert hud.session.state == AgentState.COMPLETED
        runner.wait_all(timeout_seconds=2.0)
        assert ("launch_app", "notepad") in backend.calls
        assert len(list(storage.traces_dir.glob("*.json"))) == 1
    finally:
        runner.close()
        runner.wait_all(timeout_seconds=2.0)
