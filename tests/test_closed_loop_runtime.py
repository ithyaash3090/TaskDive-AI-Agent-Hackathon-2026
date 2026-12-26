"""Integration tests for ClosedLoopRuntime across Enclave -> Guard -> Recovery."""

from __future__ import annotations

import json

import cv2
import httpx
import numpy as np

from taskdive import (
    AgentState,
    BoundingBox,
    GroundSource,
    InMemoryEventBus,
    UIElementNode,
    VLMConfig,
)
from taskdive.agents import (
    ClosedLoopRunResult,
    ClosedLoopRuntime,
    ClosedLoopStepRecord,
    InMemoryRecoveryCache,
    OSKinematicsExecutor,
    PlannerAgent,
    RecoveryAgent,
    StateVerifier,
)
from taskdive.enclave import OCRWord, PIIEnclave
from taskdive.graph import HybridGroundingRouter, LlamaServerClient, UIATreeSnapshot, WindowGeometry
from taskdive.guard import PolicyGate, ZeroEgressMonitor
from taskdive.schemas import ApprovalDecision


class _StubBackend:
    def __init__(self, on_action=None) -> None:
        self.calls: list[tuple[str, object]] = []
        self._on_action = on_action

    def move_to(self, x: int, y: int, duration: float = 0.12) -> None:
        self.calls.append(("move_to", (x, y)))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.calls.append(("click", (x, y)))
        if self._on_action:
            self._on_action("click")

    def write_text(self, text: str, interval: float = 0.01) -> None:
        self.calls.append(("write_text", text))
        if self._on_action:
            self._on_action("write_text")

    def press_key(self, key: str) -> None:
        self.calls.append(("press_key", key))
        if self._on_action:
            self._on_action("press_key")

    def hotkey(self, *keys: str) -> None:
        self.calls.append(("hotkey", keys))

    def scroll(
        self, clicks: int, x: int | None = None, y: int | None = None
    ) -> None:
        self.calls.append(("scroll", clicks))


class _RecordingLedger:
    def __init__(self) -> None:
        self.steps: list[tuple[str, ClosedLoopStepRecord]] = []
        self.runs: list[ClosedLoopRunResult] = []

    def record_step(self, run_id: str, record: ClosedLoopStepRecord) -> None:
        self.steps.append((run_id, record))

    def record_run(self, result: ClosedLoopRunResult) -> None:
        self.runs.append(result)


def _make_runtime(
    steps_payload: list[dict],
    backend: _StubBackend,
    *,
    ocr_fn=None,
    recovery_cache=None,
    ledger=None,
    max_recovery_attempts: int = 2,
):
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps({"steps": steps_payload})}}]},
        )

    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    bus = InMemoryEventBus()
    enclave = PIIEnclave(ocr_fn=ocr_fn or (lambda _: []), bus=bus)
    router = HybridGroundingRouter(bus=bus)
    planner = PlannerAgent(client=client, enclave=enclave, bus=bus)
    policy_gate = PolicyGate(bus=bus)
    executor = OSKinematicsExecutor(
        vault=enclave.vault, policy_gate=policy_gate, backend=backend, bus=bus
    )
    verifier = StateVerifier(ssim_change_threshold=0.985)
    recovery = RecoveryAgent(
        store=recovery_cache or InMemoryRecoveryCache(),
        executor=executor,
        router=router,
        bus=bus,
        sleep_fn=lambda _: None,
    )
    egress = ZeroEgressMonitor(bus=bus)
    runtime = ClosedLoopRuntime(
        enclave=enclave,
        router=router,
        planner=planner,
        policy_gate=policy_gate,
        executor=executor,
        verifier=verifier,
        recovery=recovery,
        egress_monitor=egress,
        audit_ledger=ledger,
        bus=bus,
        max_recovery_attempts=max_recovery_attempts,
    )
    return client, planner, runtime, bus


def _sample_snapshot() -> UIATreeSnapshot:
    return UIATreeSnapshot(
        window=WindowGeometry(
            hwnd=1,
            title="Billing ERP",
            class_name="ERP",
            bounds=BoundingBox(x=0, y=0, width=640, height=480),
        ),
        nodes=[
            UIElementNode(
                element_id="inp_email",
                name="Recipient Email",
                control_type="Edit",
                bounds=BoundingBox(x=80, y=80, width=220, height=40),
                source=GroundSource.UIA_FAST_PATH,
                window_title="Billing ERP",
            ),
            UIElementNode(
                element_id="btn_submit",
                name="Submit",
                control_type="Button",
                bounds=BoundingBox(x=360, y=300, width=120, height=40),
                source=GroundSource.UIA_FAST_PATH,
                window_title="Billing ERP",
            ),
            UIElementNode(
                element_id="btn_next",
                name="Next",
                control_type="Button",
                bounds=BoundingBox(x=360, y=300, width=120, height=40),
                source=GroundSource.UIA_FAST_PATH,
                window_title="Billing ERP",
            ),
        ],
        build_time_ms=4.0,
    )


def test_closed_loop_happy_path_masks_detokenizes_verifies_and_audits() -> None:
    frame = np.full((480, 640, 3), 245, dtype=np.uint8)
    state = {"typed": False, "submitted": False}

    def on_action(kind: str) -> None:
        if kind == "write_text":
            state["typed"] = True
            cv2.rectangle(frame, (85, 85), (260, 115), (30, 40, 80), -1)
        elif kind == "click" and state["typed"]:
            state["submitted"] = True
            cv2.rectangle(frame, (365, 305), (475, 335), (66, 71, 218), -1)

    backend = _StubBackend(on_action=on_action)
    ledger = _RecordingLedger()
    steps = [
        {
            "intent": "Type recipient email",
            "action_type": "type",
            "target_element_id": "inp_email",
            "sanitized_payload": "billing@vendor.test",
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Enter vendor email",
        },
        {
            "intent": "Submit form",
            "action_type": "click",
            "target_element_id": "btn_submit",
            "sanitized_payload": None,
            "risk_tier": "EXTERNAL_COMMIT",
            "rationale": "Send form",
        },
    ]

    client, planner, runtime, bus = _make_runtime(
        steps,
        backend,
        ocr_fn=lambda _: [
            OCRWord(
                text="billing@vendor.test",
                bounds=BoundingBox(x=10, y=10, width=140, height=20),
            )
        ],
        ledger=ledger,
    )
    snap = _sample_snapshot()
    with client, planner, runtime:
        result = runtime.run(
            command="Type billing@vendor.test and submit",
            frame_provider=lambda: frame,
            uia_provider=lambda: snap,
            review_handler=lambda st, _: ApprovalDecision(
                step_id=st.step_id, approved=True
            ),
            run_id="run-closed-1",
        )

    assert result.final_state == AgentState.COMPLETED
    assert result.steps_verified == 2
    assert result.recovery_attempts == 0
    assert result.egress_report.zero_egress_verified is True
    assert ("write_text", "billing@vendor.test") in backend.calls
    assert len(ledger.runs) == 1
    assert len(ledger.steps) == 2

    bus_json = json.dumps([e.model_dump(mode="json") for e in bus.history()])
    assert "billing@vendor.test" not in bus_json


def test_closed_loop_recovers_after_modal_and_bounds_retries() -> None:
    frame = np.full((480, 640, 3), 245, dtype=np.uint8)
    flags = {"modal_dismissed": False}

    def on_action(kind: str) -> None:
        if kind == "press_key":
            flags["modal_dismissed"] = True
        elif kind == "click" and flags["modal_dismissed"]:
            cv2.rectangle(frame, (365, 305), (475, 335), (40, 120, 60), -1)

    backend = _StubBackend(on_action=on_action)
    cache = InMemoryRecoveryCache()
    steps = [
        {
            "intent": "Click Next button",
            "action_type": "click",
            "target_element_id": "btn_next",
            "sanitized_payload": None,
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Advance to next screen",
        }
    ]
    snap = _sample_snapshot()

    client, planner, runtime, _ = _make_runtime(
        steps, backend, recovery_cache=cache, max_recovery_attempts=2
    )
    with client, planner, runtime:
        healed_res = runtime.run(
            command="Click next",
            frame_provider=lambda: frame,
            uia_provider=lambda: UIATreeSnapshot(
                window=WindowGeometry(
                    hwnd=1,
                    title="Session Popup" if not flags["modal_dismissed"] else "Billing ERP",
                    class_name="ERP",
                    bounds=snap.window.bounds,
                ),
                nodes=snap.nodes,
                build_time_ms=3.0,
            ),
            app_signature="Billing ERP",
            run_id="run-heal-1",
        )

    assert healed_res.final_state == AgentState.COMPLETED
    assert healed_res.recovery_attempts == 1
    assert healed_res.steps_executed == 2

    stuck_frame = np.full((480, 640, 3), 245, dtype=np.uint8)
    stuck_backend = _StubBackend()
    client2, planner2, runtime2, _ = _make_runtime(
        steps, stuck_backend, recovery_cache=cache, max_recovery_attempts=2
    )
    with client2, planner2, runtime2:
        exhausted = runtime2.run(
            command="Click next",
            frame_provider=lambda: stuck_frame,
            uia_provider=lambda: snap,
            app_signature="Billing ERP",
            run_id="run-stuck-1",
        )

    assert exhausted.final_state == AgentState.FAILED
    assert exhausted.recovery_attempts == 2
    assert exhausted.cached_recoveries == 0
    assert "retry bound" in exhausted.detail.lower()


def test_runtime_refreshes_uia_snapshot_after_step_to_ground_newly_opened_app() -> None:
    steps = [
        {
            "intent": "Launch Chrome",
            "action_type": "launch",
            "target_element_id": "active_screen",
            "sanitized_payload": "chrome",
            "risk_tier": "REVERSIBLE_UI",
        },
        {
            "intent": "Play video",
            "action_type": "click",
            "target_element_id": "Play button",
            "sanitized_payload": None,
            "risk_tier": "REVERSIBLE_UI",
        },
    ]
    launched = {"done": False}
    frame = np.full((480, 640, 3), 245, dtype=np.uint8)

    class _LaunchAndClickBackend(_StubBackend):
        def launch_app(self, app_name: str) -> None:
            self.calls.append(("launch_app", app_name))
            launched["done"] = True
            cv2.rectangle(frame, (100, 100), (220, 150), (30, 120, 220), -1)

    def on_action(op: str) -> None:
        if op == "click":
            cv2.rectangle(frame, (124, 114), (196, 136), (255, 255, 255), 3)
            cv2.putText(
                frame, "PLAYING", (130, 131), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (15, 15, 15), 2
            )

    def make_uia() -> UIATreeSnapshot:
        if not launched["done"]:
            return UIATreeSnapshot(
                window=WindowGeometry(
                    hwnd=1, title="Desktop", class_name="Progman",
                    bounds=BoundingBox(x=0, y=0, width=640, height=480),
                ),
                nodes=[],
                build_time_ms=1.0,
            )
        return UIATreeSnapshot(
            window=WindowGeometry(
                hwnd=2, title="YouTube - Chrome", class_name="Chrome",
                bounds=BoundingBox(x=0, y=0, width=640, height=480),
            ),
            nodes=[
                UIElementNode(
                    element_id="btn_play",
                    name="Play video",
                    control_type="Button",
                    bounds=BoundingBox(x=120, y=110, width=80, height=30),
                    source=GroundSource.UIA_FAST_PATH,
                )
            ],
            build_time_ms=2.0,
        )

    backend = _LaunchAndClickBackend(on_action=on_action)
    client, planner, runtime, _ = _make_runtime(steps, backend)
    with client, planner, runtime:
        res = runtime.run(
            command="open chrome and play video",
            frame_provider=lambda: frame,
            uia_provider=make_uia,
            run_id="run-reground-1",
        )

    assert res.final_state == AgentState.COMPLETED
    assert ("launch_app", "chrome") in backend.calls
    assert ("click", (160, 125)) in backend.calls
