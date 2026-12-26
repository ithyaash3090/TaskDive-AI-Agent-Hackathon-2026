"""Unit tests for the PlannerAgent over tokenized UI states."""

from __future__ import annotations

import json

import httpx
import pytest

from taskdive import (
    BoundingBox,
    EventTopic,
    GroundSource,
    InMemoryEventBus,
    RiskTier,
    UIElementNode,
    VLMConfig,
)
from taskdive.agents import CompiledPlan, PlannerAgent, PlannerError, classify_step_risk
from taskdive.enclave import PIIEnclave
from taskdive.graph import LlamaServerClient, LlamaVLMGrounder


def test_classify_step_risk_enforces_commit_floor() -> None:
    assert (
        classify_step_risk("click", "Click Submit Invoice", model_risk="REVERSIBLE_UI")
        == RiskTier.EXTERNAL_COMMIT
    )
    assert (
        classify_step_risk("click", "Pay vendor", model_risk="SAFE_READ")
        == RiskTier.EXTERNAL_COMMIT
    )
    assert (
        classify_step_risk("read", "Extract invoice total", model_risk="SAFE_READ")
        == RiskTier.SAFE_READ
    )
    assert (
        classify_step_risk("type", "Draft vendor note", model_risk="REVERSIBLE_UI")
        == RiskTier.REVERSIBLE_UI
    )


def test_planner_sanitizes_pii_before_vlm_and_bus_and_resolves_targets() -> None:
    captured_bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_bodies.append(body)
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
                                            "intent": "Type vendor email [EMAIL_1]",
                                            "action_type": "type",
                                            "target_element_id": "inp_vendor",
                                            "sanitized_payload": "[EMAIL_1]",
                                            "risk_tier": "REVERSIBLE_UI",
                                            "rationale": "Fill recipient field",
                                        },
                                        {
                                            "intent": "Click Submit for [INVOICE_ID_1]",
                                            "action_type": "click",
                                            "target_element_id": "Submit",
                                            "sanitized_payload": None,
                                            "risk_tier": "REVERSIBLE_UI",
                                            "rationale": "Finalize submission",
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
    enclave = PIIEnclave()
    bus = InMemoryEventBus()

    elements = [
        UIElementNode(
            element_id="inp_vendor",
            name="Recipient billing@vendor.test",
            control_type="Edit",
            bounds=BoundingBox(x=120, y=140, width=260, height=32),
            source=GroundSource.UIA_FAST_PATH,
        ),
        UIElementNode(
            element_id="btn_submit",
            name="Submit",
            control_type="Button",
            bounds=BoundingBox(x=400, y=300, width=100, height=36),
            source=GroundSource.UIA_FAST_PATH,
        ),
    ]

    with client, PlannerAgent(client=client, enclave=enclave, bus=bus) as planner:
        plan = planner.compile_plan(
            command="Email billing@vendor.test for INV-99421 and submit",
            elements=elements,
            window_title="Billing Portal",
            run_id="run-plan-1",
        )

    assert isinstance(plan, CompiledPlan)
    assert len(captured_bodies) == 1
    user_prompt = captured_bodies[0]["messages"][1]["content"]
    assert "billing@vendor.test" not in user_prompt
    assert "INV-99421" not in user_prompt
    assert "[EMAIL_1]" in user_prompt
    assert "[INVOICE_ID_1]" in user_prompt

    assert len(plan.steps) == 2
    assert plan.steps[0].target is not None
    assert plan.steps[0].target.element_id == "inp_vendor"
    assert plan.steps[0].sanitized_payload == "[EMAIL_1]"
    assert plan.steps[0].risk_tier == RiskTier.REVERSIBLE_UI
    assert plan.steps[1].target is not None
    assert plan.steps[1].target.element_id == "btn_submit"
    assert plan.steps[1].risk_tier == RiskTier.EXTERNAL_COMMIT
    assert not plan.has_ungrounded_steps

    history = bus.history(topic=EventTopic.PLAN_COMPILED, run_id="run-plan-1")
    assert len(history) == 1
    payload_str = json.dumps(history[0].payload)
    assert "billing@vendor.test" not in payload_str
    assert "INV-99421" not in payload_str


def test_planner_rejects_empty_commands_or_empty_plans() -> None:
    def empty_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"steps": []}'}}]})

    client = LlamaServerClient(
        VLMConfig(), transport=httpx.MockTransport(empty_handler)
    )
    with client, PlannerAgent(client=client) as planner:
        with pytest.raises(PlannerError):
            planner.compile_plan("   ", [])
        with pytest.raises(PlannerError):
            planner.compile_plan("Click button", [])


def test_llama_vlm_grounder_compat_with_complete_json() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {"message": {"content": '{"found": true, "bbox_1000": [10, 10, 90, 90]}'}}
                ]
            },
        )

    from taskdive.graph import ROICropSpec

    spec = ROICropSpec(
        screen_width=800,
        screen_height=600,
        crop_box=BoundingBox(x=0, y=0, width=800, height=600),
        encoded_width=800,
        encoded_height=600,
        scale_factor=1.0,
    )
    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    with client:
        grounder = LlamaVLMGrounder(client)
        out = grounder("Button", b"\x89PNG", spec, "App", ())
    assert out["found"] is True


def test_planner_retries_once_without_noisy_controls_on_empty_steps() -> None:
    calls = {"count": 0}

    def handler(_: httpx.Request) -> httpx.Response:
        calls["count"] += 1
        steps = (
            []
            if calls["count"] == 1
            else [
                {
                    "intent": "Open Spotify",
                    "action_type": "launch",
                    "target_element_id": "active_screen",
                    "sanitized_payload": "spotify",
                    "risk_tier": "REVERSIBLE_UI",
                },
                {
                    "intent": "Click Play button",
                    "action_type": "click",
                    "target_element_id": "focused_window",
                    "sanitized_payload": None,
                    "risk_tier": "REVERSIBLE_UI",
                },
            ]
        )
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"steps": steps})}}]}
        )

    noisy_controls = [
        UIElementNode(
            element_id=f"pane_{i}",
            name=f"Container {i}",
            control_type="PaneControl",
            bounds=BoundingBox(x=0, y=0, width=100, height=40),
            source=GroundSource.UIA_FAST_PATH,
        )
        for i in range(40)
    ]
    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    with client, PlannerAgent(client=client) as planner:
        plan = planner.compile_plan("open spotify and play music", noisy_controls)

    assert calls["count"] == 2
    assert len(plan.steps) == 2
    assert plan.steps[0].action_type == "launch"
    # Pointer click must stay ungrounded (not blind screen center) until runtime grounds the opened window.
    assert plan.steps[1].target is None


def test_recovery_agent_none_sleep_fn_and_post_launch_window_title_reset() -> None:
    import time
    from taskdive.agents import RecoveryAgent

    agent = RecoveryAgent(sleep_fn=None)
    assert agent._sleep is time.sleep

    def handler(_: httpx.Request) -> httpx.Response:
        steps = [
            {
                "intent": "Launch Notepad",
                "action_type": "launch",
                "target_element_id": "active_screen",
                "sanitized_payload": "notepad",
                "risk_tier": "REVERSIBLE_UI",
            },
            {
                "intent": "Type essay",
                "action_type": "type",
                "target_element_id": "focused_window",
                "sanitized_payload": "Hello world",
                "risk_tier": "REVERSIBLE_UI",
            },
        ]
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"steps": steps})}}]}
        )

    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    with client, PlannerAgent(client=client) as planner:
        plan = planner.compile_plan("type about urself", [], window_title="Antigravity IDE")
    assert plan.steps[1].target is not None
    assert plan.steps[1].target.window_title == ""
