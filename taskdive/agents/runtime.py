"""Closed-loop runtime connecting Enclave, Graph, Guard, Executor, Verifier & Recovery."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Protocol
from uuid import uuid4

import numpy as np
from pydantic import BaseModel, Field

from taskdive.agents.executor import OSKinematicsExecutor
from taskdive.agents.planner import CompiledPlan, PlannerAgent
from taskdive.agents.recovery import RecoveryAgent
from taskdive.agents.risk_summary import build_approval_event
from taskdive.agents.steering import RunController, SteeringAction
from taskdive.agents.verifier import StateVerifier
from taskdive.bus import InMemoryEventBus
from taskdive.enclave.capture import CapturedFrame
from taskdive.enclave.enclave import PIIEnclave
from taskdive.graph.hybrid_router import HybridGroundingRouter
from taskdive.graph.uia_tree import UIATreeSnapshot, WindowGeometry
from taskdive.guard.egress import EgressTelemetryReport, ZeroEgressMonitor
from taskdive.guard.policy import PolicyGate
from taskdive.schemas import (
    AgentState,
    ApprovalDecision,
    BlockerClass,
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    GroundSource,
    PlannedStep,
    RiskTier,
    UIElementNode,
)

CaptureFrameProvider = Callable[[], CapturedFrame | np.ndarray]
UIASnapshotProvider = Callable[[], UIATreeSnapshot | None]
ReviewHandler = Callable[[PlannedStep, ExecutionEvent], ApprovalDecision]


class ClosedLoopStepRecord(BaseModel):
    """Per-step execution, verification, and bounded recovery metrics."""

    step_id: str
    intent: str = ""
    action_type: str
    risk_tier: RiskTier
    ground_source: GroundSource
    target_name: str = ""
    target_bounds: BoundingBox | None = None
    sanitized_payload: str | None = None
    verified: bool
    roi_ssim: float
    attempts: int = Field(ge=0)
    recovery_attempts: int = Field(ge=0)
    cached_recovery_used: bool = False
    latency_ms: float = Field(ge=0.0)
    detail: str = ""


class ClosedLoopRunResult(BaseModel):
    """End-to-end outcome and telemetry returned by ClosedLoopRuntime."""

    run_id: str
    final_state: AgentState
    sanitized_command: str
    steps_executed: int = Field(ge=0)
    steps_verified: int = Field(ge=0)
    recovery_attempts: int = Field(ge=0)
    cached_recoveries: int = Field(ge=0)
    step_records: list[ClosedLoopStepRecord] = Field(default_factory=list)
    egress_report: EgressTelemetryReport
    elapsed_ms: float = Field(ge=0.0)
    detail: str = ""


class AuditLedgerProtocol(Protocol):
    """Storage protocol satisfied by SQLite audit ledgers."""

    def record_step(self, run_id: str, record: ClosedLoopStepRecord) -> None: ...

    def record_run(self, result: ClosedLoopRunResult) -> None: ...


def _to_bgr(frame: CapturedFrame | np.ndarray) -> np.ndarray:
    arr = frame.image_bgr if isinstance(frame, CapturedFrame) else frame
    return arr.copy()


def _find_matching_node(
    snapshot: UIATreeSnapshot | None,
    target: UIElementNode | None,
) -> UIElementNode | None:
    if snapshot is None or target is None:
        return None
    exact = [node for node in snapshot.nodes if node.element_id == target.element_id]
    matches = exact or [
        node for node in snapshot.nodes
        if target.name and node.name == target.name
        and node.properties.get("panel") == target.properties.get("panel")
    ]
    return matches[0] if len(matches) == 1 else None


def _current_control(snapshot, target, enclave):
    """Refresh coordinates only when the original window and panel still match."""
    if not snapshot or snapshot.window.hwnd != target.properties["window_handle"]:
        return None
    matches = []
    for node in snapshot.nodes:
        if node.control_type != target.control_type or not node.properties.get("is_enabled", True):
            continue
        if target.name != enclave.sanitize_text(node.name):
            continue
        panel = enclave.sanitize_text(node.properties.get("panel", ""))
        if panel != target.properties.get("panel", ""):
            continue
        if target.properties.get("automation_id") and node.element_id != target.element_id:
            continue
        matches.append(node)
    if len(matches) != 1:
        return None
    return target.model_copy(update={"bounds": matches[0].bounds})


class ClosedLoopRuntime:
    """Connects Enclave -> Hybrid Graph -> Guard -> Executor -> Verifier -> Recovery."""

    def __init__(
        self,
        enclave: PIIEnclave,
        router: HybridGroundingRouter,
        planner: PlannerAgent,
        policy_gate: PolicyGate,
        executor: OSKinematicsExecutor,
        verifier: StateVerifier,
        recovery: RecoveryAgent,
        *,
        controller: RunController | None = None,
        egress_monitor: ZeroEgressMonitor | None = None,
        audit_ledger: AuditLedgerProtocol | None = None,
        bus: InMemoryEventBus | None = None,
        max_recovery_attempts: int = 2,
    ) -> None:
        if max_recovery_attempts < 0:
            raise ValueError("max_recovery_attempts must be >= 0")
        self.enclave = enclave
        self.router = router
        self.planner = planner
        self.policy_gate = policy_gate
        self.executor = executor
        self.verifier = verifier
        self.recovery = recovery
        self._owns_controller = controller is None
        self.controller = controller or RunController(planner=planner, bus=bus)
        self.egress_monitor = egress_monitor or ZeroEgressMonitor(bus=bus)
        self.audit_ledger = audit_ledger
        self._bus = bus
        self.max_recovery_attempts = max_recovery_attempts

    def __enter__(self) -> ClosedLoopRuntime:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Clean up owned RunController listeners."""
        if self._owns_controller:
            self.controller.close()

    def _emit_state(self, run_id: str, state: AgentState, step_id: str = "", *, detail="") -> None:
        if self._bus is None:
            return
        payload: dict[str, object] = {"state": state.value}
        if detail:
            payload["detail"] = detail
        if step_id:
            payload["step_id"] = step_id
        self._bus.publish(
            ExecutionEvent(
                topic=EventTopic.AGENT_STATE_CHANGED,
                run_id=run_id,
                source_agent="runtime",
                payload=payload,
            )
        )

    def _emit_verified(
        self,
        run_id: str,
        step_id: str,
        *,
        passed: bool,
        roi_ssim: float,
        attempt: int | None = None,
    ) -> None:
        if self._bus is None:
            return
        payload: dict[str, object] = {
            "step_id": step_id,
            "passed": passed,
            "roi_ssim": roi_ssim,
        }
        if attempt is not None:
            payload["attempt"] = attempt
        self._bus.publish(
            ExecutionEvent(
                topic=EventTopic.STATE_VERIFIED,
                run_id=run_id,
                source_agent="runtime",
                payload=payload,
            )
        )

    def _obtain_approval(
        self,
        plan: CompiledPlan,
        step_index: int,
        step: PlannedStep,
        review_handler: ReviewHandler | None,
    ) -> tuple[PlannedStep, ApprovalDecision | None, AgentState | None, str]:
        if review_handler is None:
            return (
                step,
                None,
                AgentState.AWAITING_APPROVAL,
                "EXTERNAL_COMMIT requires HITL approval handler.",
            )

        current_step = step
        req_id = uuid4().hex
        event = build_approval_event(
            current_step,
            run_id=plan.run_id,
            request_id=req_id,
            enclave=self.enclave,
        )
        if self._bus is not None:
            self._bus.publish(event)

        for _ in range(3):
            decision = review_handler(current_step, event)
            ctrl_out = self.controller.handle_approval_decision(
                plan, step_index=step_index, decision=decision
            )
            if ctrl_out.action == SteeringAction.CONTINUE:
                return current_step, decision, None, ""
            if ctrl_out.action == SteeringAction.REAPPROVAL_REQUESTED:
                assert ctrl_out.active_step is not None
                current_step = ctrl_out.active_step
                plan = plan.model_copy(
                    update={
                        "steps": [
                            *plan.steps[:step_index],
                            current_step,
                            *plan.steps[step_index + 1 :],
                        ]
                    }
                )
                event = build_approval_event(
                    current_step,
                    run_id=plan.run_id,
                    request_id=ctrl_out.next_request_id,
                    enclave=self.enclave,
                )
                continue
            return (
                current_step,
                None,
                AgentState.INTERRUPTED,
                ctrl_out.detail or "Aborted by operator.",
            )

        return (
            current_step,
            None,
            AgentState.INTERRUPTED,
            "Exceeded inline-edit re-approval attempts.",
        )

    def _finish(
        self,
        *,
        run_id: str,
        final_state: AgentState,
        sanitized_command: str,
        step_records: list[ClosedLoopStepRecord],
        t0: float,
        detail: str,
    ) -> ClosedLoopRunResult:
        self._emit_state(run_id, final_state, detail=detail)
        egress = self.egress_monitor.report()
        result = ClosedLoopRunResult(
            run_id=run_id,
            final_state=final_state,
            sanitized_command=sanitized_command,
            steps_executed=sum(r.attempts for r in step_records),
            steps_verified=sum(1 for r in step_records if r.verified),
            recovery_attempts=sum(r.recovery_attempts for r in step_records),
            cached_recoveries=sum(
                1 for r in step_records if r.cached_recovery_used and r.verified
            ),
            step_records=step_records,
            egress_report=egress,
            elapsed_ms=round((time.perf_counter() - t0) * 1000.0, 2),
            detail=detail,
        )
        if self.audit_ledger is not None:
            for rec in step_records:
                self.audit_ledger.record_step(run_id, rec)
            self.audit_ledger.record_run(result)
        return result

    def run(
        self,
        command: str,
        frame_provider: CaptureFrameProvider,
        *,
        uia_provider: UIASnapshotProvider | None = None,
        review_handler: ReviewHandler | None = None,
        window_title: str = "",
        app_signature: str = "",
        run_id: str | None = None,
    ) -> ClosedLoopRunResult:
        """Execute a command end-to-end with bounded verification recovery."""
        if not command.strip():
            raise ValueError("command must not be empty.")

        eff_run_id = run_id or uuid4().hex
        self.controller.begin_run(eff_run_id)
        t0 = time.perf_counter()
        step_records: list[ClosedLoopStepRecord] = []
        safe_cmd = self.enclave.sanitize_text(command.strip())

        with self.egress_monitor.session(run_id=eff_run_id):
            self._emit_state(eff_run_id, AgentState.CAPTURING)
            initial_frame = frame_provider()
            masked_bgr, _ = self.enclave.process_frame(initial_frame, run_id=eff_run_id)

            self._emit_state(eff_run_id, AgentState.GROUNDING)
            uia_snap = uia_provider() if uia_provider is not None else None
            eff_window = window_title or (uia_snap.window.title if uia_snap else "")
            eff_app = app_signature or eff_window or "desktop"
            nodes = uia_snap.nodes if uia_snap is not None else []

            plan = self.planner.compile_plan(
                command=command,
                elements=nodes,
                window_title=eff_window,
                run_id=eff_run_id,
                hybrid_router=self.router,
                masked_frame=masked_bgr,
            )
            safe_cmd = plan.sanitized_command

            for idx, step in enumerate(plan.steps):
                step_t0 = time.perf_counter()
                if self.controller.is_interrupted(eff_run_id):
                    return self._finish(
                        run_id=eff_run_id,
                        final_state=AgentState.INTERRUPTED,
                        sanitized_command=safe_cmd,
                        step_records=step_records,
                        t0=t0,
                        detail="Interrupted before step execution.",
                    )

                active_step = step
                if active_step.target is None:
                    fallback_snap = uia_snap or UIATreeSnapshot(
                        window=WindowGeometry(
                            hwnd=0,
                            title=eff_window,
                            class_name="",
                            bounds=BoundingBox(
                                x=0,
                                y=0,
                                width=int(masked_bgr.shape[1]),
                                height=int(masked_bgr.shape[0]),
                            ),
                        ),
                        nodes=[],
                        build_time_ms=0.0,
                    )
                    routed = self.router.ground(
                        query=active_step.intent,
                        snapshot=fallback_snap,
                        frame=masked_bgr,
                        run_id=eff_run_id,
                    )
                    if routed.target is None:
                        step_records.append(
                            ClosedLoopStepRecord(
                                step_id=active_step.step_id,
                                intent=active_step.intent,
                                action_type=active_step.action_type,
                                risk_tier=(
                                    active_step.risk_tier or RiskTier.REVERSIBLE_UI
                                ),
                                ground_source=routed.tier_used,
                                sanitized_payload=active_step.sanitized_payload,
                                verified=False,
                                roi_ssim=1.0,
                                attempts=0,
                                recovery_attempts=0,
                                latency_ms=round(
                                    (time.perf_counter() - step_t0) * 1000.0, 2
                                ),
                                detail="Target could not be grounded.",
                            )
                        )
                        return self._finish(
                            run_id=eff_run_id,
                            final_state=AgentState.FAILED,
                            sanitized_command=safe_cmd,
                            step_records=step_records,
                            t0=t0,
                            detail=f"Step {active_step.step_id} target missing.",
                        )
                    active_step = active_step.model_copy(
                        update={"target": routed.target}
                    )

                gate = self.policy_gate.evaluate(active_step, run_id=None)
                approved_decision: ApprovalDecision | None = None
                if gate.requires_approval:
                    self._emit_state(
                        eff_run_id, AgentState.AWAITING_APPROVAL, active_step.step_id
                    )
                    (
                        active_step,
                        approved_decision,
                        stop_state,
                        stop_reason,
                    ) = self._obtain_approval(plan, idx, active_step, review_handler)
                    if stop_state is not None:
                        return self._finish(
                            run_id=eff_run_id,
                            final_state=stop_state,
                            sanitized_command=safe_cmd,
                            step_records=step_records,
                            t0=t0,
                            detail=stop_reason,
                        )
                elif not gate.allowed:
                    return self._finish(
                        run_id=eff_run_id,
                        final_state=AgentState.FAILED,
                        sanitized_command=safe_cmd,
                        step_records=step_records,
                        t0=t0,
                        detail=gate.reason,
                    )

                attempts = 0
                recovery_count = 0
                cached_used = False
                verified = False
                last_ssim = 1.0
                last_detail = ""
                skip_reexecute = False

                while True:
                    if self.controller.is_interrupted(eff_run_id):
                        return self._finish(
                            run_id=eff_run_id,
                            final_state=AgentState.INTERRUPTED,
                            sanitized_command=safe_cmd,
                            step_records=step_records,
                            t0=t0,
                            detail="Interrupted during step verification loop.",
                        )

                    pre_frame = frame_provider()
                    pre_bgr = _to_bgr(pre_frame)
                    pre_uia = uia_provider() if uia_provider is not None else uia_snap

                    if not skip_reexecute:
                        target = active_step.target
                        if (
                            target is not None
                            and target.properties.get("window_handle")
                            and active_step.action_type.lower() in {
                                "click", "double_click", "right_click", "hover", "type"
                            }
                        ):
                            current = _current_control(pre_uia, target, self.enclave)
                            if current is None or (
                                approved_decision is not None and current.bounds != target.bounds
                            ):
                                last_detail = "Window or panel changed. Check the target and retry."
                                break
                            active_step = active_step.model_copy(update={"target": current})
                        self._emit_state(
                            eff_run_id, AgentState.EXECUTING, active_step.step_id
                        )
                        exec_out = self.executor.execute_step(
                            active_step,
                            approval_decision=approved_decision,
                            run_id=eff_run_id,
                        )
                        attempts += 1
                        if not exec_out.executed:
                            last_detail = exec_out.detail
                            break
                        approved_decision = None

                    skip_reexecute = False
                    self._emit_state(
                        eff_run_id, AgentState.VERIFYING, active_step.step_id
                    )
                    post_frame = frame_provider()
                    post_bgr = _to_bgr(post_frame)
                    post_uia = uia_provider() if uia_provider is not None else uia_snap

                    action_lower = active_step.action_type.strip().lower()
                    focus_transition = action_lower in {
                        "launch",
                        "open",
                        "open_app",
                        "hotkey",
                        "key",
                    }
                    b_focus = (
                        f"{pre_uia.window.hwnd}:{pre_uia.window.title}"
                        if focus_transition and pre_uia is not None
                        else None
                    )
                    a_focus = (
                        f"{post_uia.window.hwnd}:{post_uia.window.title}"
                        if focus_transition and post_uia is not None
                        else None
                    )
                    b_node = _find_matching_node(pre_uia, active_step.target)
                    a_node = _find_matching_node(post_uia, active_step.target)
                    roi_box = None
                    if (
                        active_step.target is not None
                        and active_step.target.element_id == "focused_window"
                        and post_uia is not None
                    ):
                        edit_after = next(
                            (
                                n
                                for n in post_uia.nodes
                                if any(
                                    k in n.control_type
                                    for k in ("Document", "Edit")
                                )
                            ),
                            None,
                        )
                        if edit_after is not None:
                            roi_box = edit_after.bounds
                            a_node = edit_after
                            b_node = _find_matching_node(pre_uia, edit_after)

                    verif = self.verifier.verify_step(
                        active_step,
                        pre_bgr,
                        post_bgr,
                        before_node=b_node or active_step.target,
                        after_node=a_node,
                        before_focus_id=b_focus,
                        after_focus_id=a_focus,
                        roi_override=roi_box,
                        run_id=None,
                    )
                    last_ssim = verif.roi_ssim
                    last_detail = verif.detail
                    self._emit_verified(
                        eff_run_id,
                        active_step.step_id,
                        passed=verif.passed,
                        roi_ssim=verif.roi_ssim,
                        attempt=recovery_count if recovery_count > 0 else None,
                    )

                    if verif.passed:
                        verified = True
                        break

                    if gate.risk_tier == RiskTier.EXTERNAL_COMMIT:
                        last_detail = "External action unconfirmed. Check the app before retrying."
                        break

                    if recovery_count >= self.max_recovery_attempts:
                        last_detail = (
                            f"Recovery retry bound ({self.max_recovery_attempts}) "
                            "exhausted."
                        )
                        break

                    recovery_count += 1
                    self._emit_state(
                        eff_run_id, AgentState.RECOVERING, active_step.step_id
                    )
                    masked_post, _ = self.enclave.process_frame(post_frame)
                    post_win = post_uia.window.title if post_uia else eff_window
                    win_bounds = post_uia.window.bounds if post_uia else None
                    rec_out = self.recovery.recover(
                        active_step,
                        verif,
                        app_signature=eff_app,
                        active_window=post_win,
                        masked_frame=masked_post,
                        window_bounds=win_bounds,
                        uia_snapshot=post_uia,
                        run_id=eff_run_id,
                        attempt=recovery_count,
                        max_attempts=self.max_recovery_attempts,
                    )
                    cached_used = cached_used or rec_out.cached_hit
                    if not rec_out.healed:
                        last_detail = rec_out.detail
                        break

                    if rec_out.resolved_step is not None:
                        active_step = rec_out.resolved_step
                    if rec_out.blocker == BlockerClass.SPINNER_WAIT:
                        skip_reexecute = True

                assert active_step.target is not None
                step_records.append(
                    ClosedLoopStepRecord(
                        step_id=active_step.step_id,
                        intent=active_step.intent,
                        action_type=active_step.action_type,
                        risk_tier=active_step.risk_tier or RiskTier.REVERSIBLE_UI,
                        ground_source=active_step.target.source,
                        target_name=active_step.target.name,
                        target_bounds=active_step.target.bounds,
                        sanitized_payload=active_step.sanitized_payload,
                        verified=verified,
                        roi_ssim=last_ssim,
                        attempts=attempts,
                        recovery_attempts=recovery_count,
                        cached_recovery_used=cached_used,
                        latency_ms=round((time.perf_counter() - step_t0) * 1000.0, 2),
                        detail=last_detail,
                    )
                )
                if not verified:
                    return self._finish(
                        run_id=eff_run_id,
                        final_state=AgentState.FAILED,
                        sanitized_command=safe_cmd,
                        step_records=step_records,
                        t0=t0,
                        detail=last_detail,
                    )

                if idx + 1 < len(plan.steps):
                    masked_bgr, _ = self.enclave.process_frame(frame_provider())
                    if uia_provider is not None:
                        uia_snap = uia_provider()
                        if uia_snap is not None and uia_snap.window.title:
                            eff_window = uia_snap.window.title

        return self._finish(
            run_id=eff_run_id,
            final_state=AgentState.COMPLETED,
            sanitized_command=safe_cmd,
            step_records=step_records,
            t0=t0,
            detail="All steps verified cleanly.",
        )
