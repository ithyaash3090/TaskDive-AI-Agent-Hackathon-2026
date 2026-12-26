"""Unit tests for BlockerClassifier and RecoveryAgent."""

from __future__ import annotations

import json

import httpx
import numpy as np

from taskdive import (
    BlockerClass,
    BoundingBox,
    EventTopic,
    GroundSource,
    InMemoryEventBus,
    PlannedStep,
    RiskTier,
    UIElementNode,
    VLMConfig,
)
from taskdive.agents import (
    BlockerClassifier,
    InMemoryRecoveryCache,
    OSKinematicsExecutor,
    RecoveryAgent,
)
from taskdive.graph import AnchorFusionEngine, AnchorRegistry, LlamaServerClient
from taskdive.hud.recovery import RecoveryFeedback
from taskdive.schemas import VerificationOutcome


class _FakeOSBackend:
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


def _sample_step() -> PlannedStep:
    return PlannedStep(
        step_id="step-erp-1",
        intent="Click Save Invoice",
        action_type="click",
        target=UIElementNode(
            element_id="btn_save",
            name="Save Invoice",
            control_type="Button",
            bounds=BoundingBox(x=300, y=400, width=100, height=40),
            source=GroundSource.UIA_FAST_PATH,
            window_title="Legacy ERP",
        ),
        risk_tier=RiskTier.REVERSIBLE_UI,
    )


def test_modal_popup_recovers_caches_and_matches_hud_feedback() -> None:
    bus = InMemoryEventBus()
    cache = InMemoryRecoveryCache()
    backend = _FakeOSBackend()
    executor = OSKinematicsExecutor(backend=backend, bus=bus)
    agent = RecoveryAgent(store=cache, executor=executor, bus=bus)

    step = _sample_step()
    verif = VerificationOutcome(
        step_id=step.step_id,
        passed=False,
        roi_ssim=0.99,
        uia_delta={"modal_detected": True},
        detail="Cookie or session dialog blocking",
    )

    first = agent.recover(
        step,
        verif,
        app_signature="Legacy ERP",
        run_id="run-rec-1",
        attempt=1,
        max_attempts=2,
    )
    assert first.healed is True
    assert first.blocker == BlockerClass.MODAL_POPUP
    assert first.cached_hit is False
    assert ("press_key", "escape") in backend.calls

    detected_events = bus.history(topic=EventTopic.BLOCKER_DETECTED, run_id="run-rec-1")
    applied_events = bus.history(topic=EventTopic.RECOVERY_APPLIED, run_id="run-rec-1")
    assert len(detected_events) == 1
    assert len(applied_events) == 1

    fb = RecoveryFeedback.detected(step.step_id, detected_events[0].payload)
    assert fb.blocker == BlockerClass.MODAL_POPUP
    assert fb.cached is False
    fb = fb.advance(
        EventTopic.RECOVERY_APPLIED, step.step_id, applied_events[0].payload
    )
    assert fb.phase == "checking"

    second = agent.recover(
        step,
        verif,
        app_signature="Legacy ERP",
        run_id="run-rec-2",
        attempt=1,
        max_attempts=2,
    )
    assert second.healed is True
    assert second.cached_hit is True
    assert second.plan is not None
    assert second.plan.source == "episodic_cache"


def test_spinner_wait_focus_loss_and_layout_shift_healing() -> None:
    slept: list[float] = []
    backend = _FakeOSBackend()
    executor = OSKinematicsExecutor(backend=backend)
    registry = AnchorRegistry()
    win = BoundingBox(x=0, y=0, width=800, height=600)
    step = _sample_step()
    assert step.target is not None
    anchor = AnchorFusionEngine().create_anchor(
        step.target, win, window_title="Legacy ERP", app_signature="Legacy ERP"
    )
    registry.register(anchor, semantic_key="Save Invoice")

    agent = RecoveryAgent(
        executor=executor,
        anchor_registry=registry,
        sleep_fn=slept.append,
    )

    spinner = agent.recover(
        step,
        VerificationOutcome(
            step_id=step.step_id,
            passed=False,
            roi_ssim=0.98,
            uia_delta={"is_busy": True},
        ),
        app_signature="Legacy ERP",
    )
    assert spinner.healed is True
    assert spinner.blocker == BlockerClass.SPINNER_WAIT
    assert slept == [0.45]

    focus = agent.recover(
        step,
        None,
        app_signature="Legacy ERP",
        active_window="Notification Toast",
    )
    assert focus.healed is True
    assert focus.blocker == BlockerClass.FOCUS_LOSS
    assert any(op == "click" for op, _ in backend.calls)

    shifted_win = BoundingBox(x=100, y=100, width=1600, height=1200)
    layout = agent.recover(
        step,
        VerificationOutcome(
            step_id=step.step_id,
            passed=False,
            roi_ssim=0.95,
            uia_delta={"bounds_shifted": True},
        ),
        app_signature="Legacy ERP",
        window_bounds=shifted_win,
    )
    assert layout.healed is True
    assert layout.blocker == BlockerClass.LAYOUT_SHIFT
    assert layout.resolved_step is not None
    assert layout.resolved_step.target is not None
    assert layout.resolved_step.target.bounds != step.target.bounds


def test_vlm_fallback_classification_and_commit_safety_gate() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "blocker_class": "MODAL_POPUP",
                                    "recovery_action": "click",
                                    "target_description": "Confirm Purchase button",
                                    "risk_tier": "EXTERNAL_COMMIT",
                                    "rationale": "Confirmation dialog appeared",
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    backend = _FakeOSBackend()
    executor = OSKinematicsExecutor(backend=backend)
    frame = np.full((240, 320, 3), 245, dtype=np.uint8)

    with client:
        agent = RecoveryAgent(
            classifier=BlockerClassifier(client=client),
            executor=executor,
        )
        outcome = agent.recover(
            _sample_step(),
            VerificationOutcome(
                step_id="step-erp-1",
                passed=False,
                roi_ssim=0.97,
                detail="Unexpected prompt",
            ),
            app_signature="Legacy ERP",
            masked_frame=frame,
        )

    assert outcome.blocker == BlockerClass.MODAL_POPUP
    assert outcome.healed is False
    assert "policy" in outcome.detail.lower()
    assert backend.calls == []
