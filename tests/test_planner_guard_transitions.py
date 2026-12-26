"""Integration tests validating Planner + PolicyGate + RunController transitions."""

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
    PlanGuardCoordinator,
    PlannerAgent,
    RunController,
)
from taskdive.enclave import PIIEnclave
from taskdive.graph import LlamaServerClient
from taskdive.guard import PolicyGate
from taskdive.hud.approval import Review
from taskdive.schemas import ApprovalDecision


def _make_node(
    element_id: str,
    name: str,
    control_type: str,
    x: int,
    y: int,
    source: GroundSource = GroundSource.UIA_FAST_PATH,
    window_title: str = "Desktop App",
) -> UIElementNode:
    return UIElementNode(
        element_id=element_id,
        name=name,
        control_type=control_type,
        bounds=BoundingBox(x=x, y=y, width=140, height=36),
        source=source,
        window_title=window_title,
    )


def test_form_fill_scenario_gates_only_submit_and_preserves_privacy() -> None:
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
                                            "intent": "Read total from invoice",
                                            "action_type": "read",
                                            "target_element_id": "lbl_total",
                                            "sanitized_payload": None,
                                            "risk_tier": "SAFE_READ",
                                            "rationale": "Capture invoice subtotal",
                                        },
                                        {
                                            "intent": "Enter billing@vendor.test",
                                            "action_type": "type",
                                            "target_element_id": "inp_email",
                                            "sanitized_payload": "billing@vendor.test",
                                            "risk_tier": "REVERSIBLE_UI",
                                            "rationale": "Fill vendor email field",
                                        },
                                        {
                                            "intent": "Submit reimbursement form",
                                            "action_type": "click",
                                            "target_element_id": "btn_submit",
                                            "sanitized_payload": "Approve INV-1004",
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

    elements = [
        _make_node("lbl_total", "Invoice Total", "Text", 20, 40),
        _make_node("inp_email", "Vendor Email", "Edit", 20, 100),
        _make_node("btn_submit", "Submit Form", "Button", 20, 180),
    ]
    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    enclave = PIIEnclave()
    bus = InMemoryEventBus()
    run_id = "run-form-fill-1"

    executed: list[PlannedStep] = []
    seen_reviews: list[Review] = []

    def approve_commit(step: PlannedStep, event: ExecutionEvent) -> ApprovalDecision:
        seen_reviews.append(Review.read(event))
        return ApprovalDecision(step_id=step.step_id, approved=True)

    with (
        client,
        PlannerAgent(client=client, enclave=enclave, bus=bus) as planner,
        PlanGuardCoordinator(
            planner=planner,
            policy_gate=PolicyGate(bus=bus),
            bus=bus,
        ) as coord,
    ):
        plan = planner.compile_plan(
            command="Fill billing@vendor.test for INV-1004 and submit",
            elements=elements,
            window_title="Expense Form",
            run_id=run_id,
        )
        report = coord.run_plan(
            plan, executor=executed.append, review_handler=approve_commit
        )

    assert report.final_state == AgentState.COMPLETED
    assert len(report.executed_step_ids) == 3
    assert report.gated_step_ids == [plan.steps[2].step_id]
    assert len(seen_reviews) == 1
    assert seen_reviews[0].step.risk_tier == RiskTier.EXTERNAL_COMMIT
    assert executed[1].sanitized_payload == "[EMAIL_1]"
    assert enclave.vault.detokenize(executed[1].sanitized_payload or "") == (
        "billing@vendor.test"
    )

    bus_dump = json.dumps([e.model_dump(mode="json") for e in bus.history()])
    assert "billing@vendor.test" not in bus_dump
    assert "INV-1004" not in bus_dump
    assert bus.history(topic=EventTopic.PLAN_COMPILED, run_id=run_id)
    assert bus.history(topic=EventTopic.ACTION_EXECUTED, run_id=run_id)


def test_erp_entry_scenario_enforces_edit_reapproval_and_new_request_id() -> None:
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
                                            "intent": "Locate ERP cell",
                                            "action_type": "read",
                                            "target_element_id": "erp_cell",
                                            "sanitized_payload": None,
                                            "risk_tier": "SAFE_READ",
                                            "rationale": "Read ERP cell state",
                                        },
                                        {
                                            "intent": "Post ERP entry INV-7781",
                                            "action_type": "click",
                                            "target_element_id": "erp_post",
                                            "sanitized_payload": "Post INV-7781",
                                            "risk_tier": "EXTERNAL_COMMIT",
                                            "rationale": "Commit ledger entry",
                                        },
                                    ]
                                }
                            )
                        }
                    }
                ]
            },
        )

    elements = [
        _make_node(
            "erp_cell",
            "Ledger Row",
            "Custom",
            120,
            200,
            source=GroundSource.VLM_ROI_CROP,
            window_title="Legacy ERP",
        ),
        _make_node(
            "erp_post",
            "Post Ledger",
            "Button",
            400,
            340,
            source=GroundSource.VLM_ROI_CROP,
            window_title="Legacy ERP",
        ),
    ]
    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    bus = InMemoryEventBus()
    executed: list[PlannedStep] = []
    request_ids: list[str] = []

    def edit_then_approve(step: PlannedStep, event: ExecutionEvent) -> ApprovalDecision:
        review = Review.read(event)
        request_ids.append(review.request_id)
        if len(request_ids) == 1:
            return ApprovalDecision(
                step_id=step.step_id,
                approved=False,
                requires_reapproval=True,
                edited_payload="Post [INVOICE_ID_1] verified",
            )
        return ApprovalDecision(step_id=step.step_id, approved=True)

    with (
        client,
        PlannerAgent(client=client, bus=bus) as planner,
        PlanGuardCoordinator(planner=planner, bus=bus) as coord,
    ):
        plan = planner.compile_plan("Post INV-7781 to Legacy ERP", elements, "Legacy ERP")
        report = coord.run_plan(
            plan, executor=executed.append, review_handler=edit_then_approve
        )

    assert report.final_state == AgentState.COMPLETED
    assert report.reapproval_count == 1
    assert len(request_ids) == 2
    assert request_ids[0] != request_ids[1]
    assert executed[-1].sanitized_payload == "Post [INVOICE_ID_1] verified"


def test_outbound_commit_abort_and_live_steering_never_executes_commit() -> None:
    calls = {"n": 0}

    def handler(_: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            steps = [
                {
                    "intent": "Draft vendor message",
                    "action_type": "type",
                    "target_element_id": "inp_msg",
                    "sanitized_payload": "Following up on INV-301",
                    "risk_tier": "REVERSIBLE_UI",
                    "rationale": "Prepare message",
                },
                {
                    "intent": "Send outbound email",
                    "action_type": "click",
                    "target_element_id": "btn_send",
                    "sanitized_payload": "Send INV-301",
                    "risk_tier": "EXTERNAL_COMMIT",
                    "rationale": "Dispatch email",
                },
            ]
        else:
            steps = [
                {
                    "intent": "Save message as draft",
                    "action_type": "click",
                    "target_element_id": "btn_draft",
                    "sanitized_payload": None,
                    "risk_tier": "REVERSIBLE_UI",
                    "rationale": "Save draft instead of sending",
                }
            ]
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"steps": steps})}}]}
        )

    elements = [
        _make_node("inp_msg", "Message Body", "Edit", 40, 80),
        _make_node("btn_send", "Send Email", "Button", 260, 260),
        _make_node("btn_draft", "Save Draft", "Button", 120, 260),
    ]
    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    bus = InMemoryEventBus()
    executed: list[PlannedStep] = []

    def abort_commit(step: PlannedStep, event: ExecutionEvent) -> ApprovalDecision:
        Review.read(event)
        return ApprovalDecision(step_id=step.step_id, approved=False, reason="Esc abort")

    with (
        client,
        PlannerAgent(client=client, bus=bus) as planner,
        RunController(planner=planner, bus=bus) as ctrl,
        PlanGuardCoordinator(planner=planner, controller=ctrl, bus=bus) as coord,
    ):
        plan = planner.compile_plan("Draft and send INV-301", elements, "Mail")
        report = coord.run_plan(
            plan,
            executor=executed.append,
            review_handler=abort_commit,
            steering_provider=lambda _: ("Save draft instead", elements),
        )

    assert report.final_state == AgentState.COMPLETED
    assert report.replanned_count == 1
    assert report.aborted_step_ids == [plan.steps[1].step_id]
    executed_targets = [s.target.element_id for s in executed if s.target is not None]
    assert "btn_send" not in executed_targets
    assert executed_targets == ["inp_msg", "btn_draft"]
    assert bus.history(topic=EventTopic.ACTION_EXECUTED)
