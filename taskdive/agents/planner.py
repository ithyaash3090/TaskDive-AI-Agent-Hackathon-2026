"""Planner Agent compiling natural-language commands into tokenized action plans."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any
from uuid import uuid4

import numpy as np
from pydantic import BaseModel, Field, field_validator
from rapidfuzz import fuzz

from taskdive.agents.app_launcher import is_safe_app_launch_target
from taskdive.agents.risk_summary import (
    StepAnnotation,
    annotate_step,
    sanitize_step_for_hitl,
)
from taskdive.bus import InMemoryEventBus
from taskdive.config import TaskDiveConfig
from taskdive.enclave.enclave import PIIEnclave
from taskdive.graph.hybrid_router import HybridGroundingRouter
from taskdive.graph.prompts import build_planning_prompt
from taskdive.graph.uia_tree import UIATreeSnapshot, WindowGeometry
from taskdive.graph.vlm_client import LlamaServerClient
from taskdive.schemas import (
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    GroundSource,
    PlannedStep,
    RiskTier,
    UIElementNode,
)

_COMMIT_KEYWORDS = re.compile(
    r"\b(?:send|pay|delete|remove|submit|approve|transfer|confirm|publish|wire|checkout)\b",
    re.IGNORECASE,
)
_READ_KEYWORDS = re.compile(
    r"\b(?:read|inspect|extract|scroll|locate|verify|hover|check|scan|view)\b",
    re.IGNORECASE,
)
SAFE_LAUNCH_APPS = frozenset(
    {
        "notepad",
        "notepad.exe",
        "calc",
        "calc.exe",
        "calculator",
        "mspaint",
        "mspaint.exe",
        "paint",
        "explorer",
        "explorer.exe",
        "wordpad",
        "write.exe",
    }
)


class PlannerError(RuntimeError):
    """Raised when natural-language planning fails or produces an empty plan."""


class _RawPlannedStep(BaseModel):
    intent: str = Field(min_length=1)
    action_type: str = Field(min_length=1)
    target_element_id: str | None = None
    sanitized_payload: str | None = None
    risk_tier: str = RiskTier.REVERSIBLE_UI.value
    rationale: str = ""

    @field_validator("target_element_id", "sanitized_payload", mode="before")
    @classmethod
    def _coerce_optional_str(cls, value: Any) -> str | None:
        if value is None or value == "" or value == {} or value == []:
            return None
        if isinstance(value, dict):
            extracted = value.get("text") or value.get("value")
            return str(extracted) if extracted else None
        return str(value)


class _RawPlanResponse(BaseModel):
    steps: list[_RawPlannedStep] = Field(default_factory=list)


class CompiledPlan(BaseModel):
    """Ordered action plan compiled over tokenized UI controls."""

    run_id: str
    sanitized_command: str
    window_title: str = ""
    steps: list[PlannedStep]
    annotations: list[StepAnnotation] = Field(default_factory=list)
    latency_ms: float = Field(ge=0.0)
    blocked_reasons: list[str] = Field(default_factory=list)

    @property
    def has_ungrounded_steps(self) -> bool:
        return bool(self.blocked_reasons)


def classify_step_risk(
    action_type: str,
    intent: str,
    target_name: str = "",
    model_risk: str | None = None,
    payload: str | None = None,
) -> RiskTier:
    """Enforce deterministic safety-floor risk tier classification."""
    combined = f"{action_type} {intent} {target_name}"
    if _COMMIT_KEYWORDS.search(combined):
        return RiskTier.EXTERNAL_COMMIT

    action_norm = action_type.strip().lower()
    if action_norm in {"launch", "open", "open_app", "close", "close_app", "quit_app"}:
        app_key = (payload or "").strip().lower()
        is_allowed_app = app_key in SAFE_LAUNCH_APPS or is_safe_app_launch_target(payload)
        if is_allowed_app and (
            model_risk is None or model_risk.strip().upper() != RiskTier.EXTERNAL_COMMIT.value
        ):
            return RiskTier.REVERSIBLE_UI
        return RiskTier.EXTERNAL_COMMIT

    parsed_model: RiskTier | None = None
    if model_risk:
        try:
            parsed_model = RiskTier(model_risk.strip().upper())
        except ValueError:
            parsed_model = None

    if parsed_model == RiskTier.EXTERNAL_COMMIT:
        return RiskTier.EXTERNAL_COMMIT
    if parsed_model == RiskTier.SAFE_READ and _READ_KEYWORDS.search(combined):
        return RiskTier.SAFE_READ
    if parsed_model is not None:
        return parsed_model
    if _READ_KEYWORDS.search(combined):
        return RiskTier.SAFE_READ
    return RiskTier.REVERSIBLE_UI


class PlannerAgent:
    """Compiles tokenized commands + UI context into typed PlannedStep graphs."""

    def __init__(
        self,
        client: LlamaServerClient | None = None,
        enclave: PIIEnclave | None = None,
        bus: InMemoryEventBus | None = None,
        config: TaskDiveConfig | None = None,
    ) -> None:
        self.config = config or TaskDiveConfig()
        self._owns_client = client is None
        self.client = client or LlamaServerClient(self.config.vlm)
        self.enclave = enclave or PIIEnclave(self.config.privacy)
        self._bus = bus

    def __enter__(self) -> PlannerAgent:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Close owned LlamaServerClient if created internally."""
        if self._owns_client:
            self.client.close()

    def _sanitize_elements(
        self, elements: Sequence[UIElementNode]
    ) -> list[UIElementNode]:
        """Sanitize visible UI node names and string properties via PIIEnclave."""
        sanitized: list[UIElementNode] = []
        for node in elements:
            safe_props: dict[str, Any] = {}
            for key, val in node.properties.items():
                safe_props[key] = (
                    self.enclave.sanitize_text(val) if isinstance(val, str) else val
                )
            sanitized.append(
                node.model_copy(
                    update={
                        "name": self.enclave.sanitize_text(node.name),
                        "window_title": self.enclave.sanitize_text(node.window_title),
                        "properties": safe_props,
                    }
                )
            )
        return sanitized

    @staticmethod
    def _resolve_target(
        target_ref: str | None,
        elements: Sequence[UIElementNode],
    ) -> UIElementNode | None:
        """Match step target_element_id against available UIElementNodes."""
        if not target_ref or not target_ref.strip():
            return None
        needle = target_ref.strip()
        needle_lower = needle.lower()

        by_id = [node for node in elements if node.element_id.lower() == needle_lower]
        matches = by_id or [node for node in elements if node.name.lower() == needle_lower]
        if len(matches) > 1:
            raise PlannerError("Multiple controls match. Specify a panel and control.")
        if matches:
            if matches[0].properties.get("is_enabled") is False:
                raise PlannerError("The requested control is disabled.")
            return matches[0]

        best_node: UIElementNode | None = None
        best_score = 80.0
        tied = False
        for node in elements:
            if node.properties.get("is_enabled") is False:
                continue
            label = node.name or node.element_id
            score = float(fuzz.token_sort_ratio(needle_lower, label.lower()))
            if score >= best_score:
                tied = best_node is not None and score == best_score
                best_score = score
                best_node = node
        if tied:
            raise PlannerError("Multiple controls match. Specify a panel and control.")
        return best_node

    def compile_plan(
        self,
        command: str,
        elements: Sequence[UIElementNode],
        window_title: str = "",
        run_id: str | None = None,
        masked_image_png: bytes | None = None,
        hybrid_router: HybridGroundingRouter | None = None,
        masked_frame: np.ndarray | None = None,
    ) -> CompiledPlan:
        """Compile a command into an ordered list of PlannedSteps over safe state."""
        if not command.strip():
            raise PlannerError("Command must not be empty.")

        eff_run_id = run_id or uuid4().hex
        safe_command = self.enclave.sanitize_text(command.strip())
        safe_window = self.enclave.sanitize_text(window_title)
        safe_elements = self._sanitize_elements(elements)

        bundle = build_planning_prompt(
            user_command=safe_command,
            tokenized_elements=safe_elements,
            window_title=safe_window,
        )
        raw_plan, completion = self.client.infer_typed(
            _RawPlanResponse,
            system_prompt=bundle.system_prompt,
            user_prompt=bundle.user_prompt,
            image_bytes=masked_image_png,
            max_tokens=1536,
        )
        if not raw_plan.steps and safe_elements:
            compact_bundle = build_planning_prompt(
                user_command=safe_command,
                tokenized_elements=[],
                window_title=safe_window,
            )
            raw_plan, completion = self.client.infer_typed(
                _RawPlanResponse,
                system_prompt=compact_bundle.system_prompt,
                user_prompt=compact_bundle.user_prompt,
                image_bytes=masked_image_png,
                max_tokens=1536,
            )
        if not raw_plan.steps:
            raise PlannerError("Planner returned an empty step list.")

        compiled_steps: list[PlannedStep] = []
        annotations: list[StepAnnotation] = []
        blocked_reasons: list[str] = []
        launched_new_window = False

        for raw_step in raw_plan.steps:
            target = self._resolve_target(raw_step.target_element_id, safe_elements)
            action_norm = raw_step.action_type.strip().lower()
            if action_norm in {"launch", "open", "open_app"}:
                launched_new_window = True
            is_pointer_action = action_norm in {
                "click",
                "double_click",
                "right_click",
                "hover",
            }
            is_virtual_target = (
                not is_pointer_action
                and (
                    raw_step.target_element_id in {"active_screen", "focused_window"}
                    or action_norm
                    in {"launch", "open", "open_app", "close", "close_app", "quit_app", "hotkey", "key"}
                )
            )
            if target is None and is_virtual_target:
                frame_bounds = (
                    BoundingBox(
                        x=0,
                        y=0,
                        width=int(masked_frame.shape[1]),
                        height=int(masked_frame.shape[0]),
                    )
                    if masked_frame is not None
                    else (
                        safe_elements[0].bounds
                        if safe_elements
                        else BoundingBox(x=0, y=0, width=1920, height=1080)
                    )
                )
                virtual_id = (
                    raw_step.target_element_id
                    if raw_step.target_element_id in {"active_screen", "focused_window"}
                    else "focused_window"
                )
                target = UIElementNode(
                    element_id=virtual_id,
                    name=(
                        "Focused Window"
                        if virtual_id == "focused_window"
                        else "Active Screen"
                    ),
                    control_type="Window",
                    bounds=frame_bounds,
                    source=GroundSource.UIA_FAST_PATH,
                    window_title="" if launched_new_window else safe_window,
                )
            elif (
                target is None
                and hybrid_router is not None
                and masked_frame is not None
            ):
                query = raw_step.target_element_id or raw_step.intent
                fallback_snap = UIATreeSnapshot(
                    window=WindowGeometry(
                        hwnd=0,
                        title=safe_window,
                        class_name="",
                        bounds=BoundingBox(
                            x=0,
                            y=0,
                            width=int(masked_frame.shape[1]),
                            height=int(masked_frame.shape[0]),
                        ),
                    ),
                    nodes=list(safe_elements),
                    build_time_ms=0.0,
                )
                routed = hybrid_router.ground(
                    query=query,
                    snapshot=fallback_snap,
                    frame=masked_frame,
                    run_id=eff_run_id,
                )
                target = routed.target

            safe_intent = self.enclave.sanitize_text(raw_step.intent)
            safe_payload = (
                self.enclave.sanitize_text(raw_step.sanitized_payload)
                if raw_step.sanitized_payload is not None
                else None
            )
            safe_rationale = self.enclave.sanitize_text(raw_step.rationale)
            risk_tier = classify_step_risk(
                action_type=raw_step.action_type,
                intent=safe_intent,
                target_name=target.name if target else "",
                model_risk=raw_step.risk_tier,
                payload=safe_payload,
            )

            raw_compiled = PlannedStep(
                intent=safe_intent,
                action_type=raw_step.action_type,
                target=target,
                sanitized_payload=safe_payload,
                risk_tier=risk_tier,
                rationale=safe_rationale,
            )
            step = sanitize_step_for_hitl(raw_compiled, enclave=self.enclave)
            note = annotate_step(step, enclave=self.enclave)
            if not step.rationale:
                step = step.model_copy(update={"rationale": note.plain_summary})
            err = step.readiness_error()
            if err is not None:
                blocked_reasons.append(f"{step.step_id}: {err}")
            compiled_steps.append(step)
            annotations.append(note)

        if self._bus is not None:
            bus_steps = [
                {
                    "step_id": step.step_id,
                    "action_type": step.action_type,
                    "risk_tier": step.risk_tier.value if step.risk_tier else None,
                    "risk_label": note.risk_label,
                    "plain_summary": note.plain_summary,
                    "ready": step.readiness_error() is None,
                }
                for step, note in zip(compiled_steps, annotations, strict=True)
            ]
            self._bus.publish(
                ExecutionEvent(
                    topic=EventTopic.PLAN_COMPILED,
                    run_id=eff_run_id,
                    source_agent="planner",
                    payload={
                        "window_title": safe_window,
                        "step_count": len(compiled_steps),
                        "steps": bus_steps,
                    },
                )
            )

        return CompiledPlan(
            run_id=eff_run_id,
            sanitized_command=safe_command,
            window_title=safe_window,
            steps=compiled_steps,
            annotations=annotations,
            latency_ms=completion.latency_ms,
            blocked_reasons=blocked_reasons,
        )
