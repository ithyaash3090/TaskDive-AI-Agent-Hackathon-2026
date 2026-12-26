"""Coordinator bridging PlannerAgent, PolicyGate, and RunController."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from uuid import uuid4

from pydantic import BaseModel, Field

from taskdive.agents.planner import CompiledPlan, PlannerAgent
from taskdive.agents.risk_summary import build_approval_event
from taskdive.agents.steering import RunController, SteeringAction
from taskdive.bus import InMemoryEventBus
from taskdive.guard.policy import PolicyGate
from taskdive.schemas import (
    AgentState,
    ApprovalDecision,
    EventTopic,
    ExecutionEvent,
    PlannedStep,
    RiskTier,
    UIElementNode,
)

StepExecutorFn = Callable[[PlannedStep], None]
ReviewDecisionFn = Callable[[PlannedStep, ExecutionEvent], ApprovalDecision]
SteeringProviderFn = Callable[[PlannedStep], tuple[str, Sequence[UIElementNode]] | None]


class StepTransitionRecord(BaseModel):
    """Audit record of a single Planner -> PolicyGate -> Executor transition."""

    step_id: str
    risk_tier: RiskTier | None = None
    requires_approval: bool = False
    approved: bool = False
    executed: bool = False
    aborted: bool = False
    reapproval_count: int = 0
    reason: str = ""


class PlanExecutionReport(BaseModel):
    """Summary of multi-step execution across Planner, PolicyGate, and Controller."""

    run_id: str
    final_state: AgentState
    executed_step_ids: list[str] = Field(default_factory=list)
    gated_step_ids: list[str] = Field(default_factory=list)
    aborted_step_ids: list[str] = Field(default_factory=list)
    reapproval_count: int = 0
    replanned_count: int = 0
    transitions: list[StepTransitionRecord] = Field(default_factory=list)


class PlanGuardCoordinator:
    """Executes CompiledPlans through PolicyGate and RunController HITL rules."""

    def __init__(
        self,
        planner: PlannerAgent,
        policy_gate: PolicyGate | None = None,
        controller: RunController | None = None,
        bus: InMemoryEventBus | None = None,
    ) -> None:
        self.planner = planner
        self.bus = bus
        self.policy_gate = policy_gate or PolicyGate(bus=bus)
        self._owns_controller = controller is None
        self.controller = controller or RunController(planner=planner, bus=bus)

    def __enter__(self) -> PlanGuardCoordinator:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Close owned RunController if created internally."""
        if self._owns_controller:
            self.controller.close()

    def _emit_state(self, run_id: str, state: AgentState, step_id: str = "") -> None:
        if self.bus is None:
            return
        payload: dict[str, object] = {"state": state.value}
        if step_id:
            payload["step_id"] = step_id
        self.bus.publish(
            ExecutionEvent(
                topic=EventTopic.AGENT_STATE_CHANGED,
                run_id=run_id,
                source_agent="coordinator",
                payload=payload,
            )
        )

    def run_plan(
        self,
        plan: CompiledPlan,
        executor: StepExecutorFn,
        review_handler: ReviewDecisionFn | None = None,
        steering_provider: SteeringProviderFn | None = None,
        max_replans: int = 2,
    ) -> PlanExecutionReport:
        """Run compiled steps sequentially while enforcing PolicyGate & Esc rules."""
        run_id = plan.run_id
        self.controller.begin_run(run_id)

        executed_ids: list[str] = []
        gated_ids: list[str] = []
        aborted_ids: list[str] = []
        transitions: list[StepTransitionRecord] = []
        total_reapprovals = 0
        total_replans = 0

        active_plan = plan
        step_idx = 0

        while step_idx < len(active_plan.steps):
            if self.controller.is_interrupted(run_id):
                return PlanExecutionReport(
                    run_id=run_id,
                    final_state=AgentState.INTERRUPTED,
                    executed_step_ids=executed_ids,
                    gated_step_ids=gated_ids,
                    aborted_step_ids=aborted_ids,
                    reapproval_count=total_reapprovals,
                    replanned_count=total_replans,
                    transitions=transitions,
                )

            step = active_plan.steps[step_idx]
            gate_result = self.policy_gate.evaluate(step, run_id=None)

            if not gate_result.allowed and not gate_result.requires_approval:
                aborted_ids.append(step.step_id)
                transitions.append(
                    StepTransitionRecord(
                        step_id=step.step_id,
                        risk_tier=gate_result.risk_tier,
                        requires_approval=False,
                        aborted=True,
                        reason=gate_result.reason,
                    )
                )
                self._emit_state(run_id, AgentState.FAILED, step.step_id)
                return PlanExecutionReport(
                    run_id=run_id,
                    final_state=AgentState.FAILED,
                    executed_step_ids=executed_ids,
                    gated_step_ids=gated_ids,
                    aborted_step_ids=aborted_ids,
                    reapproval_count=total_reapprovals,
                    replanned_count=total_replans,
                    transitions=transitions,
                )

            step_to_run = step
            reapprovals_here = 0

            if gate_result.requires_approval:
                gated_ids.append(step.step_id)
                self._emit_state(run_id, AgentState.AWAITING_APPROVAL, step.step_id)

                if review_handler is None:
                    aborted_ids.append(step.step_id)
                    transitions.append(
                        StepTransitionRecord(
                            step_id=step.step_id,
                            risk_tier=gate_result.risk_tier,
                            requires_approval=True,
                            aborted=True,
                            reason="No review handler available for EXTERNAL_COMMIT.",
                        )
                    )
                    return PlanExecutionReport(
                        run_id=run_id,
                        final_state=AgentState.AWAITING_APPROVAL,
                        executed_step_ids=executed_ids,
                        gated_step_ids=gated_ids,
                        aborted_step_ids=aborted_ids,
                        reapproval_count=total_reapprovals,
                        replanned_count=total_replans,
                        transitions=transitions,
                    )

                approved = False
                req_id = uuid4().hex
                approval_event = build_approval_event(
                    step_to_run,
                    run_id=run_id,
                    request_id=req_id,
                    enclave=self.planner.enclave,
                )
                if self.bus is not None:
                    self.bus.publish(approval_event)

                for _ in range(3):
                    decision = review_handler(step_to_run, approval_event)
                    policy_outcome = self.policy_gate.apply_decision(
                        step_to_run, decision, run_id=run_id
                    )
                    steer_info = (
                        steering_provider(step_to_run)
                        if (
                            not decision.approved
                            and not decision.requires_reapproval
                            and steering_provider is not None
                        )
                        else None
                    )
                    steer_instr, steer_nodes = (
                        steer_info if steer_info is not None else ("", None)
                    )
                    ctrl_outcome = self.controller.handle_approval_decision(
                        active_plan,
                        step_index=step_idx,
                        decision=decision,
                        current_elements=steer_nodes,
                        steering_instruction=steer_instr,
                    )

                    if ctrl_outcome.action == SteeringAction.REAPPROVAL_REQUESTED:
                        reapprovals_here += 1
                        total_reapprovals += 1
                        assert ctrl_outcome.active_step is not None
                        step_to_run = ctrl_outcome.active_step
                        active_plan = active_plan.model_copy(
                            update={
                                "steps": [
                                    *active_plan.steps[:step_idx],
                                    step_to_run,
                                    *active_plan.steps[step_idx + 1 :],
                                ]
                            }
                        )
                        approval_event = build_approval_event(
                            step_to_run,
                            run_id=run_id,
                            request_id=ctrl_outcome.next_request_id,
                            enclave=self.planner.enclave,
                        )
                        continue

                    if (
                        ctrl_outcome.action == SteeringAction.REPLANNED
                        and ctrl_outcome.compiled_plan is not None
                        and total_replans < max_replans
                    ):
                        total_replans += 1
                        aborted_ids.append(step.step_id)
                        transitions.append(
                            StepTransitionRecord(
                                step_id=step.step_id,
                                risk_tier=gate_result.risk_tier,
                                requires_approval=True,
                                aborted=True,
                                reapproval_count=reapprovals_here,
                                reason="Aborted and replanned via live steering.",
                            )
                        )
                        active_plan = ctrl_outcome.compiled_plan
                        step_idx = 0
                        break

                    if (
                        ctrl_outcome.action == SteeringAction.CONTINUE
                        and policy_outcome.allowed
                    ):
                        approved = True
                        break

                    aborted_ids.append(step.step_id)
                    transitions.append(
                        StepTransitionRecord(
                            step_id=step.step_id,
                            risk_tier=gate_result.risk_tier,
                            requires_approval=True,
                            aborted=True,
                            reapproval_count=reapprovals_here,
                            reason=ctrl_outcome.detail or policy_outcome.reason,
                        )
                    )
                    return PlanExecutionReport(
                        run_id=run_id,
                        final_state=AgentState.INTERRUPTED,
                        executed_step_ids=executed_ids,
                        gated_step_ids=gated_ids,
                        aborted_step_ids=aborted_ids,
                        reapproval_count=total_reapprovals,
                        replanned_count=total_replans,
                        transitions=transitions,
                    )
                else:
                    aborted_ids.append(step.step_id)
                    return PlanExecutionReport(
                        run_id=run_id,
                        final_state=AgentState.INTERRUPTED,
                        executed_step_ids=executed_ids,
                        gated_step_ids=gated_ids,
                        aborted_step_ids=aborted_ids,
                        reapproval_count=total_reapprovals,
                        replanned_count=total_replans,
                        transitions=transitions,
                    )

                if not approved:
                    continue

            if self.controller.is_interrupted(run_id):
                return PlanExecutionReport(
                    run_id=run_id,
                    final_state=AgentState.INTERRUPTED,
                    executed_step_ids=executed_ids,
                    gated_step_ids=gated_ids,
                    aborted_step_ids=aborted_ids,
                    reapproval_count=total_reapprovals,
                    replanned_count=total_replans,
                    transitions=transitions,
                )

            self._emit_state(run_id, AgentState.EXECUTING, step_to_run.step_id)
            executor(step_to_run)
            if self.bus is not None:
                self.bus.publish(
                    ExecutionEvent(
                        topic=EventTopic.ACTION_EXECUTED,
                        run_id=run_id,
                        source_agent="executor",
                        payload={
                            "step_id": step_to_run.step_id,
                            "action_type": step_to_run.action_type,
                            "risk_tier": (
                                step_to_run.risk_tier.value
                                if step_to_run.risk_tier
                                else None
                            ),
                        },
                    )
                )
            executed_ids.append(step_to_run.step_id)
            transitions.append(
                StepTransitionRecord(
                    step_id=step_to_run.step_id,
                    risk_tier=gate_result.risk_tier,
                    requires_approval=gate_result.requires_approval,
                    approved=gate_result.requires_approval,
                    executed=True,
                    reapproval_count=reapprovals_here,
                    reason=gate_result.reason,
                )
            )
            step_idx += 1

        self._emit_state(run_id, AgentState.COMPLETED)
        return PlanExecutionReport(
            run_id=run_id,
            final_state=AgentState.COMPLETED,
            executed_step_ids=executed_ids,
            gated_step_ids=gated_ids,
            aborted_step_ids=aborted_ids,
            reapproval_count=total_reapprovals,
            replanned_count=total_replans,
            transitions=transitions,
        )
