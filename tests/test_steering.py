"""Unit tests for mid-flight Esc interrupt handling and live plan steering."""

from __future__ import annotations

import json

import httpx

from taskdive import (
    AgentState,
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    GroundSource,
    InMemoryEventBus,
    PlannedStep,
    RiskTier,
    UIElementNode,
    VLMConfig,
)
from taskdive.agents import (
    CompiledPlan,
    InterruptReason,
    PlannerAgent,
    RunController,
    SteeringAction,
)
from taskdive.graph import LlamaServerClient
from taskdive.hud.approval import Review
from taskdive.schemas import ApprovalDecision


def _sample_nodes() -> list[UIElementNode]:
    return [
        UIElementNode(
            element_id="inp_note",
            name="Vendor Note",
            control_type="Edit",
            bounds=BoundingBox(x=100, y=120, width=220, height=34),
            source=GroundSource.UIA_FAST_PATH,
        ),
        UIElementNode(
            element_id="btn_send",
            name="Send Email",
            control_type="Button",
            bounds=BoundingBox(x=360, y=280, width=120, height=38),
            source=GroundSource.UIA_FAST_PATH,
        ),
        UIElementNode(
            element_id="btn_save_draft",
            name="Save Draft",
            control_type="Button",
            bounds=BoundingBox(x=220, y=280, width=120, height=38),
            source=GroundSource.UIA_FAST_PATH,
        ),
    ]


def test_bus_interrupt_immediately_halts_run_and_blocks_decision() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"steps": []}'}}]})

    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    bus = InMemoryEventBus()
    nodes = _sample_nodes()
    plan = CompiledPlan(
        run_id="run-esc-1",
        sanitized_command="Send email",
        steps=[
            PlannedStep(
                step_id="st-1",
                intent="Send email",
                action_type="click",
                target=nodes[1],
                risk_tier=RiskTier.EXTERNAL_COMMIT,
            )
        ],
        latency_ms=10.0,
    )

    with (
        client,
        PlannerAgent(client=client, bus=bus) as planner,
        RunController(planner=planner, bus=bus) as ctrl,
    ):
        ctrl.begin_run("run-esc-1")
        assert not ctrl.is_interrupted("run-esc-1")

        bus.publish(
            ExecutionEvent(
                topic=EventTopic.AGENT_STATE_CHANGED,
                run_id="run-esc-1",
                source_agent="hud",
                payload={"state": AgentState.INTERRUPTED.value},
            )
        )
        assert ctrl.is_interrupted("run-esc-1")
        assert ctrl.interrupt_reason("run-esc-1") == InterruptReason.USER_ESC

        outcome = ctrl.handle_approval_decision(
            plan,
            step_index=0,
            decision=ApprovalDecision(step_id="st-1", approved=True),
        )
        assert outcome.action == SteeringAction.HALTED


def test_inline_edit_requires_fresh_reapproval_and_rejects_pii_or_missing_tokens() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"steps": []}'}}]})

    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    bus = InMemoryEventBus()
    nodes = _sample_nodes()
    commit_step = PlannedStep(
        step_id="st-commit",
        intent="Send payment notice to [EMAIL_1]",
        action_type="click",
        target=nodes[1],
        sanitized_payload="Reminder for [EMAIL_1]",
        risk_tier=RiskTier.EXTERNAL_COMMIT,
    )
    plan = CompiledPlan(
        run_id="run-edit-1",
        sanitized_command="Send notice",
        steps=[commit_step],
        latency_ms=5.0,
    )

    with (
        client,
        PlannerAgent(client=client, bus=bus) as planner,
        RunController(planner=planner, bus=bus) as ctrl,
    ):
        ctrl.begin_run("run-edit-1")
        valid_edit = ctrl.handle_approval_decision(
            plan,
            step_index=0,
            decision=ApprovalDecision(
                step_id="st-commit",
                approved=False,
                requires_reapproval=True,
                edited_payload="Updated reminder for [EMAIL_1] today",
            ),
        )
        assert valid_edit.action == SteeringAction.REAPPROVAL_REQUESTED
        assert valid_edit.next_request_id is not None
        assert valid_edit.active_step is not None
        assert (
            valid_edit.active_step.sanitized_payload
            == "Updated reminder for [EMAIL_1] today"
        )

        approval_events = bus.history(
            topic=EventTopic.APPROVAL_REQUESTED, run_id="run-edit-1"
        )
        assert len(approval_events) == 1
        review = Review.read(approval_events[0])
        assert review.request_id == valid_edit.next_request_id

        bad_edit = ctrl.handle_approval_decision(
            plan,
            step_index=0,
            decision=ApprovalDecision(
                step_id="st-commit",
                approved=False,
                requires_reapproval=True,
                edited_payload="Dropped token and leaked alice@corp.test",
            ),
        )
        assert bad_edit.action == SteeringAction.HALTED
        assert ctrl.is_interrupted("run-edit-1")


def test_aborted_step_with_steering_replans_from_live_ui_graph() -> None:
    seen_prompts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        seen_prompts.append(body["messages"][1]["content"])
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
                                            "intent": "Save draft instead of sending",
                                            "action_type": "click",
                                            "target_element_id": "btn_save_draft",
                                            "sanitized_payload": None,
                                            "risk_tier": "REVERSIBLE_UI",
                                            "rationale": "Store draft safely",
                                        }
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
    nodes = _sample_nodes()
    initial_plan = CompiledPlan(
        run_id="run-steer-1",
        sanitized_command="Fill note and send",
        window_title="Mail Composer",
        steps=[
            PlannedStep(
                step_id="st-1",
                intent="Fill note",
                action_type="type",
                target=nodes[0],
                sanitized_payload="Follow up",
                risk_tier=RiskTier.REVERSIBLE_UI,
            ),
            PlannedStep(
                step_id="st-2",
                intent="Send email",
                action_type="click",
                target=nodes[1],
                risk_tier=RiskTier.EXTERNAL_COMMIT,
            ),
        ],
        latency_ms=12.0,
    )

    with (
        client,
        PlannerAgent(client=client, bus=bus) as planner,
        RunController(planner=planner, bus=bus) as ctrl,
    ):
        ctrl.begin_run("run-steer-1")
        steered = ctrl.handle_approval_decision(
            initial_plan,
            step_index=1,
            decision=ApprovalDecision(
                step_id="st-2", approved=False, reason="Save draft instead"
            ),
            current_elements=nodes,
            steering_instruction="Save draft for user@example.test instead",
        )
        assert steered.action == SteeringAction.REPLANNED
        assert not ctrl.is_interrupted("run-steer-1")
        assert steered.active_step is not None
        assert steered.active_step.target is not None
        assert steered.active_step.target.element_id == "btn_save_draft"
        assert steered.active_step.risk_tier == RiskTier.REVERSIBLE_UI
        assert "user@example.test" not in seen_prompts[0]
        assert "[EMAIL_1]" in seen_prompts[0]
