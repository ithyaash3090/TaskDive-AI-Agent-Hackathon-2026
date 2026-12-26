"""Unit tests for Planner risk annotations and plain-language HITL summaries."""

from __future__ import annotations

import json

import httpx
import pytest

from taskdive import (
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
    PlannerAgent,
    annotate_step,
    build_approval_event,
    sanitize_step_for_hitl,
)
from taskdive.graph import LlamaServerClient
from taskdive.hud.approval import Review


def test_annotate_step_and_build_approval_event_compatible_with_review() -> None:
    target = UIElementNode(
        element_id="btn_send",
        name="Send invoice to billing@vendor.test\nnow",
        control_type="Button",
        bounds=BoundingBox(x=320, y=420, width=140, height=40),
        source=GroundSource.UIA_FAST_PATH,
        window_title="ERP Billing",
    )
    step = PlannedStep(
        step_id="step-hitl-1",
        intent="Send invoice INV-4410 to billing@vendor.test",
        action_type="click_submit_button",
        target=target,
        sanitized_payload="Invoice INV-4410 for billing@vendor.test [draft]",
        risk_tier=RiskTier.EXTERNAL_COMMIT,
        rationale="Dispatch outbound vendor invoice",
    )

    note = annotate_step(step)
    assert note.risk_tier == RiskTier.EXTERNAL_COMMIT
    assert note.risk_label == "Approval required"
    assert note.approval_required is True
    assert note.hitl_valid is True
    assert "billing@vendor.test" not in note.plain_summary
    assert "INV-4410" not in note.plain_summary
    assert "[EMAIL_1]" in note.plain_summary
    assert "[INVOICE_ID_1]" in note.plain_summary
    assert "(draft)" in note.plain_summary

    event = build_approval_event(step, run_id="run-1", request_id="req-99")
    assert event.topic == EventTopic.APPROVAL_REQUESTED
    review = Review.read(event)
    assert review.request_id == "req-99"
    assert review.step.step_id == "step-hitl-1"
    assert "billing@vendor.test" not in review.destination
    assert "INV-4410" not in review.payload


def test_sanitize_step_truncates_oversized_fields_and_drops_empty_payload() -> None:
    long_name = "VeryLongButtonLabel " * 10
    step = PlannedStep(
        step_id="s-2",
        intent="Click button",
        action_type="a" * 80,
        target=UIElementNode(
            element_id="b1",
            name=long_name,
            control_type="Button",
            bounds=BoundingBox(x=10, y=10, width=80, height=30),
            source=GroundSource.UIA_FAST_PATH,
        ),
        sanitized_payload="   ",
        risk_tier=RiskTier.EXTERNAL_COMMIT,
    )
    safe = sanitize_step_for_hitl(step)
    assert len(safe.action_type) <= 48
    assert safe.target is not None
    assert len(safe.target.name) <= 90
    assert safe.sanitized_payload is None

    ev = build_approval_event(safe, run_id="run-2")
    assert Review.read(ev).step.step_id == "s-2"


def test_build_approval_event_rejects_non_commit_or_missing_target() -> None:
    read_step = PlannedStep(
        step_id="s-read",
        intent="Inspect total",
        action_type="read",
        target=UIElementNode(
            element_id="lbl_total",
            name="Total",
            control_type="Text",
            bounds=BoundingBox(x=10, y=10, width=50, height=20),
            source=GroundSource.UIA_FAST_PATH,
        ),
        risk_tier=RiskTier.SAFE_READ,
    )
    with pytest.raises(ValueError):
        build_approval_event(read_step, run_id="run-1")

    no_target = PlannedStep(
        step_id="s-missing",
        intent="Pay",
        action_type="click",
        risk_tier=RiskTier.EXTERNAL_COMMIT,
    )
    with pytest.raises(ValueError):
        build_approval_event(no_target, run_id="run-1")


def test_planner_compile_attaches_annotations_and_summaries() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "steps": [
                                        {
                                            "intent": "Read subtotal",
                                            "action_type": "read",
                                            "target_element_id": "lbl_sub",
                                            "sanitized_payload": None,
                                            "risk_tier": "SAFE_READ",
                                            "rationale": "",
                                        },
                                        {
                                            "intent": "Submit payment",
                                            "action_type": "click",
                                            "target_element_id": "btn_pay",
                                            "sanitized_payload": "Pay INV-8812",
                                            "risk_tier": "EXTERNAL_COMMIT",
                                            "rationale": "Authorize transfer",
                                        },
                                    ]
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    bus = InMemoryEventBus()
    elements = [
        UIElementNode(
            element_id="lbl_sub",
            name="Subtotal",
            control_type="Text",
            bounds=BoundingBox(x=10, y=20, width=100, height=24),
            source=GroundSource.UIA_FAST_PATH,
        ),
        UIElementNode(
            element_id="btn_pay",
            name="Pay Now",
            control_type="Button",
            bounds=BoundingBox(x=200, y=300, width=120, height=36),
            source=GroundSource.UIA_FAST_PATH,
            window_title="Vendor Portal",
        ),
    ]

    with client, PlannerAgent(client=client, bus=bus) as planner:
        plan = planner.compile_plan("Check subtotal then pay", elements, run_id="r-1")

    assert len(plan.annotations) == 2
    assert plan.annotations[0].risk_label == "Read only"
    assert plan.annotations[1].risk_label == "Approval required"
    assert plan.annotations[1].approval_required is True
    assert plan.steps[0].rationale != ""
    assert "INV-8812" not in plan.annotations[1].plain_summary
    assert Review.read(build_approval_event(plan.steps[1], run_id="r-1")).step.step_id == (
        plan.steps[1].step_id
    )
