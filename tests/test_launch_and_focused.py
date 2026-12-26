"""Tests for safe desktop app launching and focused-window execution."""

from __future__ import annotations

import json

import httpx
import numpy as np

from taskdive import (
    BoundingBox,
    InMemoryEventBus,
    PlannedStep,
    RiskTier,
    UIElementNode,
    VLMConfig,
)
from taskdive.agents import (
    OSKinematicsExecutor,
    PlannerAgent,
    classify_step_risk,
)
from taskdive.enclave import PIIEnclave
from taskdive.graph import LlamaServerClient
from taskdive.guard import PolicyGate
from taskdive.schemas import GroundSource


class _LaunchSpyBackend:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def move_to(self, x: int, y: int, duration: float = 0.12) -> None:
        self.calls.append(("move_to", (x, y)))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.calls.append(("click", (x, y)))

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


def test_launch_risk_classification_and_policy_floor() -> None:
    assert (
        classify_step_risk(
            "launch", "Open Notepad", model_risk="REVERSIBLE_UI", payload="notepad"
        )
        == RiskTier.REVERSIBLE_UI
    )
    assert (
        classify_step_risk(
            "launch", "Run shell", model_risk="REVERSIBLE_UI", payload="powershell"
        )
        == RiskTier.EXTERNAL_COMMIT
    )

    gate = PolicyGate()
    target = UIElementNode(
        element_id="active_screen",
        name="Active Screen",
        control_type="Window",
        bounds=BoundingBox(x=0, y=0, width=800, height=600),
        source=GroundSource.UIA_FAST_PATH,
    )
    safe_step = PlannedStep(
        step_id="s-note",
        intent="Open Notepad",
        action_type="launch",
        target=target,
        sanitized_payload="notepad",
        risk_tier=RiskTier.REVERSIBLE_UI,
    )
    unsafe_step = PlannedStep(
        step_id="s-ps",
        intent="Launch powershell",
        action_type="launch",
        target=target,
        sanitized_payload="powershell -Command ls",
        risk_tier=RiskTier.REVERSIBLE_UI,
    )
    assert gate.evaluate(safe_step).requires_approval is False
    assert gate.evaluate(unsafe_step).requires_approval is True


def test_planner_resolves_virtual_screen_and_executor_skips_click_on_focused() -> None:
    steps = [
        {
            "intent": "Open Notepad",
            "action_type": "launch",
            "target_element_id": "active_screen",
            "sanitized_payload": "notepad",
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Launch notepad application",
        },
        {
            "intent": "Type greeting into Notepad",
            "action_type": "type",
            "target_element_id": "focused_window",
            "sanitized_payload": "hello world",
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Write into focused editor",
        },
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"steps": steps})}}]}
        )

    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    enclave = PIIEnclave(ocr_fn=lambda _: [])
    frame = np.full((300, 400, 3), 240, dtype=np.uint8)

    with client, PlannerAgent(client=client, enclave=enclave) as planner:
        plan = planner.compile_plan(
            command="open notepad and type hello world",
            elements=[],
            window_title="Desktop",
            masked_frame=frame,
        )

    assert len(plan.steps) == 2
    assert plan.steps[0].target is not None
    assert plan.steps[0].target.element_id == "active_screen"
    assert plan.steps[1].target is not None
    assert plan.steps[1].target.element_id == "focused_window"

    backend = _LaunchSpyBackend()
    executor = OSKinematicsExecutor(
        vault=enclave.vault, policy_gate=PolicyGate(), backend=backend, bus=InMemoryEventBus()
    )
    out1 = executor.execute_step(plan.steps[0])
    out2 = executor.execute_step(plan.steps[1])
    assert out1.executed is True
    assert out2.executed is True
    assert ("launch_app", "notepad") in backend.calls
    assert ("write_text", "hello world") in backend.calls
    assert not any(op == "click" for op, _ in backend.calls)
