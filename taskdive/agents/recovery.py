"""Blocker Classifier and Episodic Recovery Agent for unexpected UI states."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Sequence
from typing import Any, Protocol
from uuid import uuid4

import numpy as np
from pydantic import BaseModel, Field, field_validator

from taskdive.agents.executor import OSKinematicsExecutor
from taskdive.bus import InMemoryEventBus
from taskdive.enclave.enclave import PIIEnclave
from taskdive.graph.anchor_fusion import AnchorRegistry
from taskdive.graph.hybrid_router import HybridGroundingRouter
from taskdive.graph.prompts import build_recovery_prompt
from taskdive.graph.roi_grid import (
    ROICropSpec,
    compute_adaptive_recovery_crop,
    encode_roi_with_grid,
    normalized_box_to_screen,
)
from taskdive.graph.uia_tree import UIATreeSnapshot, WindowGeometry
from taskdive.graph.vlm_client import LlamaServerClient
from taskdive.schemas import (
    BlockerClass,
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    GroundSource,
    PlannedStep,
    RiskTier,
    UIElementNode,
    VerificationOutcome,
)

_MODAL_RE = re.compile(
    r"\b(?:modal|dialog|popup|banner|cookie|alert|session|dismiss|close)\b",
    re.IGNORECASE,
)
_SPINNER_RE = re.compile(
    r"\b(?:spinner|loading|busy|wait|pending|progress|fetching)\b",
    re.IGNORECASE,
)
_FOCUS_RE = re.compile(
    r"\b(?:focus|inactive|foreground|minimized|unfocused|window changed)\b",
    re.IGNORECASE,
)
_LAYOUT_RE = re.compile(
    r"\b(?:layout|shift|moved|resized|scroll|offset|dpi|stale bounds)\b",
    re.IGNORECASE,
)


class RecoveryStepSpec(BaseModel):
    """Single actionable healing step inside a RecoveryPlan."""

    action_type: str = Field(min_length=1)
    target_description: str = ""
    target_bounds: BoundingBox | None = None
    risk_tier: RiskTier = RiskTier.REVERSIBLE_UI
    wait_ms: int = Field(default=0, ge=0, le=10000)
    key_sequence: str | None = None
    rationale: str = ""


class RecoveryPlan(BaseModel):
    """Cached or newly synthesized recovery sequence for an app blocker."""

    blocker: BlockerClass
    app_signature: str = ""
    steps: list[RecoveryStepSpec] = Field(default_factory=list)
    source: str = "heuristic"
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)
    rationale: str = ""


class RecoveryOutcome(BaseModel):
    """Structured result emitted after classifying and attempting recovery."""

    step_id: str
    blocker: BlockerClass
    healed: bool
    cached_hit: bool = False
    attempt: int = Field(ge=1)
    max_attempts: int = Field(ge=1)
    plan: RecoveryPlan | None = None
    resolved_step: PlannedStep | None = None
    detail: str = ""


class _RawVLMRecovery(BaseModel):
    blocker_class: str = BlockerClass.UNKNOWN.value
    recovery_action: str = "key"
    target_description: str = ""
    bbox_1000: list[float] | None = None
    wait_ms: int = 0
    risk_tier: str = RiskTier.REVERSIBLE_UI.value
    rationale: str = ""

    @field_validator("bbox_1000", mode="before")
    @classmethod
    def _coerce_bbox_1000(cls, value: Any) -> list[float] | None:
        if not isinstance(value, (list, tuple)) or len(value) != 4:
            return None
        coords: list[float] = []
        for item in value:
            if isinstance(item, bool) or not isinstance(item, (int, float)):
                return None
            coords.append(float(item))
        return coords

    @field_validator("wait_ms", mode="before")
    @classmethod
    def _coerce_wait_ms(cls, value: Any) -> int:
        if value is None or isinstance(value, bool):
            return 0
        try:
            return max(0, int(value))
        except (TypeError, ValueError):
            return 0


def _resolve_vlm_box(
    raw: _RawVLMRecovery | None, crop_spec: ROICropSpec | None
) -> BoundingBox | None:
    if raw is None or crop_spec is None or not raw.bbox_1000 or len(raw.bbox_1000) != 4:
        return None
    x1, y1, x2, y2 = raw.bbox_1000
    return normalized_box_to_screen(x1, y1, x2, y2, crop_spec)


def _infer_preliminary_blocker(
    step: PlannedStep,
    verification: VerificationOutcome | None,
    blocker_hint: str,
    active_window: str,
) -> BlockerClass:
    expected_win = step.target.window_title if step.target else ""
    if (
        expected_win
        and active_window
        and expected_win.strip().lower() != active_window.strip().lower()
    ):
        return (
            BlockerClass.MODAL_POPUP
            if _MODAL_RE.search(active_window)
            else BlockerClass.FOCUS_LOSS
        )
    text = f"{blocker_hint} {verification.detail if verification else ''}"
    if _MODAL_RE.search(text):
        return BlockerClass.MODAL_POPUP
    if _LAYOUT_RE.search(text):
        return BlockerClass.LAYOUT_SHIFT
    if _FOCUS_RE.search(text):
        return BlockerClass.FOCUS_LOSS
    if _SPINNER_RE.search(text):
        return BlockerClass.SPINNER_WAIT
    if verification is not None and verification.blocker is not None:
        return verification.blocker
    return BlockerClass.UNKNOWN


class EpisodicRecoveryStore(Protocol):
    """Storage contract implemented by in-memory caches and SQLite memory stores."""

    def lookup_recovery(
        self, app_signature: str, blocker: BlockerClass
    ) -> RecoveryPlan | None: ...

    def record_recovery(
        self,
        app_signature: str,
        blocker: BlockerClass,
        plan: RecoveryPlan,
        *,
        success: bool,
    ) -> None: ...


class InMemoryRecoveryCache:
    """Thread-local dict-backed cache implementing EpisodicRecoveryStore."""

    def __init__(self) -> None:
        self._plans: dict[tuple[str, str], RecoveryPlan] = {}

    def lookup_recovery(
        self, app_signature: str, blocker: BlockerClass
    ) -> RecoveryPlan | None:
        key = (app_signature.strip().lower(), blocker.value)
        plan = self._plans.get(key)
        if plan is None:
            return None
        return plan.model_copy(update={"source": "episodic_cache"})

    def record_recovery(
        self,
        app_signature: str,
        blocker: BlockerClass,
        plan: RecoveryPlan,
        *,
        success: bool,
    ) -> None:
        key = (app_signature.strip().lower(), blocker.value)
        if success:
            self._plans[key] = plan
        elif key in self._plans:
            self._plans.pop(key, None)


def _parse_blocker_class(raw: str | None) -> BlockerClass:
    if not raw:
        return BlockerClass.UNKNOWN
    try:
        return BlockerClass(raw.strip().upper())
    except ValueError:
        return BlockerClass.UNKNOWN


def _parse_risk_tier(raw: str | None) -> RiskTier:
    if not raw:
        return RiskTier.REVERSIBLE_UI
    try:
        return RiskTier(raw.strip().upper())
    except ValueError:
        return RiskTier.REVERSIBLE_UI


class BlockerClassifier:
    """Classifies execution failures into canonical BlockerClass categories."""

    def __init__(
        self,
        client: LlamaServerClient | None = None,
        enclave: PIIEnclave | None = None,
    ) -> None:
        self.client = client
        self.enclave = enclave or PIIEnclave()

    def classify(
        self,
        step: PlannedStep,
        verification: VerificationOutcome | None = None,
        *,
        blocker_hint: str = "",
        active_window: str = "",
        masked_image_png: bytes | None = None,
        crop_spec: ROICropSpec | None = None,
        recent_blockers: Sequence[str] = (),
        max_tokens: int = 240,
    ) -> tuple[BlockerClass, _RawVLMRecovery | None]:
        """Classify blocker deterministically first, escalating to VLM if unknown."""
        explicit_blocker = (
            verification.blocker if verification is not None else None
        )
        if explicit_blocker not in (
            None,
            BlockerClass.UNKNOWN,
            BlockerClass.SPINNER_WAIT,
        ):
            return explicit_blocker, None

        expected_win = step.target.window_title if step.target else ""
        if (
            expected_win
            and active_window
            and expected_win.strip().lower() != active_window.strip().lower()
        ):
            if _MODAL_RE.search(active_window):
                return BlockerClass.MODAL_POPUP, None
            return BlockerClass.FOCUS_LOSS, None

        delta = verification.uia_delta if verification is not None else {}
        if delta.get("modal_detected") is True:
            return BlockerClass.MODAL_POPUP, None
        if delta.get("is_busy") is True or delta.get("is_enabled") is False:
            return BlockerClass.SPINNER_WAIT, None
        if delta.get("focus_lost") is True:
            return BlockerClass.FOCUS_LOSS, None
        if delta.get("bounds_shifted") is True:
            return BlockerClass.LAYOUT_SHIFT, None

        signal_text = " ".join(
            [
                blocker_hint,
                verification.detail if verification is not None else "",
                str(delta.get("status", "")),
            ]
        )
        if _MODAL_RE.search(signal_text):
            return BlockerClass.MODAL_POPUP, None
        if _SPINNER_RE.search(signal_text):
            return BlockerClass.SPINNER_WAIT, None
        if _FOCUS_RE.search(signal_text):
            return BlockerClass.FOCUS_LOSS, None
        if _LAYOUT_RE.search(signal_text):
            return BlockerClass.LAYOUT_SHIFT, None

        if explicit_blocker == BlockerClass.SPINNER_WAIT:
            return BlockerClass.SPINNER_WAIT, None

        if self.client is not None:
            safe_intent = self.enclave.sanitize_text(step.intent)
            safe_hint = self.enclave.sanitize_text(signal_text)
            safe_win = self.enclave.sanitize_text(active_window)
            bundle = build_recovery_prompt(
                failed_intent=safe_intent,
                blocker_hint=safe_hint,
                active_window=safe_win,
                spec=crop_spec,
                recent_blockers=recent_blockers,
                compact=True,
            )
            raw_vlm, _ = self.client.infer_typed(
                _RawVLMRecovery,
                system_prompt=bundle.system_prompt,
                user_prompt=bundle.user_prompt,
                image_bytes=masked_image_png,
                max_tokens=max_tokens,
            )
            return _parse_blocker_class(raw_vlm.blocker_class), raw_vlm

        return BlockerClass.UNKNOWN, None


class RecoveryAgent:
    """Heals MODAL_POPUP, SPINNER_WAIT, FOCUS_LOSS, and LAYOUT_SHIFT blockers."""

    def __init__(
        self,
        store: EpisodicRecoveryStore | None = None,
        classifier: BlockerClassifier | None = None,
        executor: OSKinematicsExecutor | None = None,
        router: HybridGroundingRouter | None = None,
        anchor_registry: AnchorRegistry | None = None,
        bus: InMemoryEventBus | None = None,
        sleep_fn: Callable[[float], None] | None = None,
    ) -> None:
        self.store: EpisodicRecoveryStore = store or InMemoryRecoveryCache()
        self.classifier = classifier or BlockerClassifier()
        self.executor = executor
        self.router = router
        self.anchor_registry = anchor_registry
        self._bus = bus
        self._sleep = sleep_fn or time.sleep

    def _emit(
        self, topic: EventTopic, run_id: str | None, payload: dict[str, Any]
    ) -> None:
        if self._bus is None or not run_id:
            return
        self._bus.publish(
            ExecutionEvent(
                topic=topic,
                run_id=run_id,
                source_agent="recovery",
                payload=payload,
            )
        )

    def _synthesize_plan(
        self,
        blocker: BlockerClass,
        app_signature: str,
        step: PlannedStep,
        vlm_suggestion: _RawVLMRecovery | None,
        crop_spec: ROICropSpec | None = None,
    ) -> RecoveryPlan:
        vlm_bounds = _resolve_vlm_box(vlm_suggestion, crop_spec)
        if blocker == BlockerClass.MODAL_POPUP:
            target_desc = (
                vlm_suggestion.target_description
                if vlm_suggestion and vlm_suggestion.target_description
                else "Close or Dismiss dialog button"
            )
            risk = (
                _parse_risk_tier(vlm_suggestion.risk_tier)
                if vlm_suggestion is not None
                else RiskTier.REVERSIBLE_UI
            )
            raw_act = (
                "key"
                if vlm_suggestion is None
                else vlm_suggestion.recovery_action
            )
            action_type = "key" if raw_act == "press_key" else raw_act
            return RecoveryPlan(
                blocker=blocker,
                app_signature=app_signature,
                steps=[
                    RecoveryStepSpec(
                        action_type=action_type,
                        target_description=target_desc,
                        target_bounds=vlm_bounds,
                        risk_tier=risk,
                        key_sequence="escape",
                        rationale=(
                            vlm_suggestion.rationale
                            if vlm_suggestion and vlm_suggestion.rationale
                            else "Dismiss blocking modal dialog."
                        ),
                    )
                ],
                source="vlm" if vlm_suggestion is not None else "heuristic",
                confidence=0.85,
            )

        if blocker == BlockerClass.SPINNER_WAIT:
            wait_ms = (
                max(100, min(2500, vlm_suggestion.wait_ms))
                if vlm_suggestion is not None and vlm_suggestion.wait_ms > 0
                else 450
            )
            return RecoveryPlan(
                blocker=blocker,
                app_signature=app_signature,
                steps=[
                    RecoveryStepSpec(
                        action_type="wait",
                        risk_tier=RiskTier.SAFE_READ,
                        wait_ms=wait_ms,
                        rationale="Wait briefly for loading spinner to settle.",
                    )
                ],
                source="vlm" if vlm_suggestion is not None else "heuristic",
                confidence=0.9,
            )

        if blocker == BlockerClass.FOCUS_LOSS:
            win = step.target.window_title if step.target else app_signature
            return RecoveryPlan(
                blocker=blocker,
                app_signature=app_signature,
                steps=[
                    RecoveryStepSpec(
                        action_type="click",
                        target_description=win or "Target application window",
                        target_bounds=vlm_bounds,
                        risk_tier=RiskTier.REVERSIBLE_UI,
                        rationale="Restore focus to target application window.",
                    )
                ],
                source="heuristic",
                confidence=0.85,
            )

        if blocker == BlockerClass.LAYOUT_SHIFT:
            target_desc = (
                step.target.name if step.target and step.target.name else step.intent
            )
            return RecoveryPlan(
                blocker=blocker,
                app_signature=app_signature,
                steps=[
                    RecoveryStepSpec(
                        action_type="reground",
                        target_description=target_desc,
                        target_bounds=vlm_bounds,
                        risk_tier=RiskTier.SAFE_READ,
                        rationale="Re-ground shifted target before retry.",
                    )
                ],
                source="vlm" if vlm_suggestion is not None else "heuristic",
                confidence=0.88,
            )

        if vlm_suggestion is not None:
            return RecoveryPlan(
                blocker=blocker,
                app_signature=app_signature,
                steps=[
                    RecoveryStepSpec(
                        action_type=vlm_suggestion.recovery_action,
                        target_description=vlm_suggestion.target_description,
                        target_bounds=vlm_bounds,
                        risk_tier=_parse_risk_tier(vlm_suggestion.risk_tier),
                        rationale=vlm_suggestion.rationale,
                    )
                ],
                source="vlm",
                confidence=0.7,
            )

        return RecoveryPlan(
            blocker=BlockerClass.UNKNOWN,
            app_signature=app_signature,
            steps=[],
            source="heuristic",
            confidence=0.0,
            rationale="No recovery strategy available for unknown blocker.",
        )

    def _build_actionable_step(
        self,
        spec: RecoveryStepSpec,
        failed_step: PlannedStep,
        app_signature: str,
        masked_frame: np.ndarray | None,
        window_bounds: BoundingBox | None,
        run_id: str | None,
        uia_snapshot: UIATreeSnapshot | None = None,
    ) -> PlannedStep | None:
        if spec.action_type == "wait":
            return None

        target_node: UIElementNode | None = None
        if spec.target_bounds is not None:
            target_node = UIElementNode(
                element_id=f"rec_vlm_{uuid4().hex[:8]}",
                name=spec.target_description or "Recovery target",
                control_type="Button" if spec.action_type == "click" else "Pane",
                bounds=spec.target_bounds,
                source=GroundSource.VLM_ROI_CROP,
                window_title=app_signature,
            )
        elif (
            spec.action_type != "key"
            and self.router is not None
            and masked_frame is not None
            and spec.target_description
        ):
            snap = uia_snapshot or UIATreeSnapshot(
                window=WindowGeometry(
                    hwnd=0,
                    title=app_signature,
                    class_name="",
                    bounds=window_bounds
                    or (
                        failed_step.target.bounds
                        if failed_step.target is not None
                        else BoundingBox(
                            x=0,
                            y=0,
                            width=int(masked_frame.shape[1]),
                            height=int(masked_frame.shape[0]),
                        )
                    ),
                ),
                nodes=[],
                build_time_ms=0.0,
            )
            routed = self.router.ground(
                query=spec.target_description,
                snapshot=snap,
                frame=masked_frame,
                focus_hint=window_bounds,
                run_id=run_id,
            )
            target_node = routed.target

        if (
            target_node is None
            and self.anchor_registry is not None
            and window_bounds is not None
        ):
            target_node = self.anchor_registry.resolve_node(
                app_signature,
                spec.target_description or (failed_step.target.name if failed_step.target else ""),
                new_window=window_bounds,
            )

        if target_node is None:
            fallback_box = (
                failed_step.target.bounds
                if failed_step.target is not None
                else window_bounds
                or BoundingBox(x=0, y=0, width=100, height=40)
            )
            target_node = UIElementNode(
                element_id=f"rec_{uuid4().hex[:8]}",
                name=spec.target_description or "Recovery target",
                control_type="Button" if spec.action_type == "click" else "Pane",
                bounds=fallback_box,
                source=GroundSource.EPISODIC_CACHE,
                window_title=app_signature,
            )

        return PlannedStep(
            intent=spec.rationale or f"Recover via {spec.action_type}",
            action_type=spec.action_type,
            target=target_node,
            sanitized_payload=spec.key_sequence,
            risk_tier=spec.risk_tier,
            rationale=spec.rationale,
        )

    def recover(
        self,
        step: PlannedStep,
        verification: VerificationOutcome | None = None,
        *,
        app_signature: str = "",
        active_window: str = "",
        blocker_hint: str = "",
        masked_frame: np.ndarray | None = None,
        window_bounds: BoundingBox | None = None,
        uia_snapshot: UIATreeSnapshot | None = None,
        recent_blockers: Sequence[str] = (),
        run_id: str | None = None,
        attempt: int = 1,
        max_attempts: int = 2,
    ) -> RecoveryOutcome:
        """Classify blocker, check episodic cache, execute safe healing, and log."""
        eff_app = (
            app_signature
            or (step.target.window_title if step.target else "")
            or active_window
            or "desktop"
        )
        encoded_png: bytes | None = None
        roi_spec: ROICropSpec | None = None
        if masked_frame is not None and self.classifier.client is not None:
            from PIL import Image
            import cv2

            rgb = cv2.cvtColor(masked_frame, cv2.COLOR_BGR2RGB)
            img_h, img_w = rgb.shape[:2]
            prelim_blocker = _infer_preliminary_blocker(
                step, verification, blocker_hint, active_window
            )
            crop_box, crop_profile = compute_adaptive_recovery_crop(
                screen_width=img_w,
                screen_height=img_h,
                focus_box=step.target.bounds if step.target is not None else None,
                window_bounds=window_bounds,
                blocker=prelim_blocker,
                retry_attempt=max(1, attempt),
            )
            encoded_png, roi_spec = encode_roi_with_grid(
                Image.fromarray(rgb),
                crop_box=crop_box,
                max_side_px=crop_profile.max_side_px,
                grid_cols=crop_profile.grid_cols,
                grid_rows=crop_profile.grid_rows,
            )

        blocker, vlm_suggestion = self.classifier.classify(
            step,
            verification,
            blocker_hint=blocker_hint,
            active_window=active_window,
            masked_image_png=encoded_png,
            crop_spec=roi_spec,
            recent_blockers=recent_blockers,
        )

        cached_plan = self.store.lookup_recovery(eff_app, blocker)
        cached_hit = cached_plan is not None
        self._emit(
            EventTopic.BLOCKER_DETECTED,
            run_id,
            {
                "step_id": step.step_id,
                "blocker": blocker.value,
                "attempt": attempt,
                "max_attempts": max_attempts,
                "cached": cached_hit,
                "app_signature": eff_app,
            },
        )

        plan = (
            cached_plan
            if cached_plan is not None
            else self._synthesize_plan(
                blocker, eff_app, step, vlm_suggestion, crop_spec=roi_spec
            )
        )
        if not plan.steps:
            return RecoveryOutcome(
                step_id=step.step_id,
                blocker=blocker,
                healed=False,
                cached_hit=cached_hit,
                attempt=attempt,
                max_attempts=max_attempts,
                plan=plan,
                detail=plan.rationale or "No recovery steps generated.",
            )

        healed_step: PlannedStep | None = None
        for spec in plan.steps:
            if spec.action_type == "wait" and spec.wait_ms > 0:
                self._sleep(spec.wait_ms / 1000.0)
                continue

            recovery_step = self._build_actionable_step(
                spec,
                step,
                eff_app,
                masked_frame,
                window_bounds,
                run_id,
                uia_snapshot=uia_snapshot,
            )
            if (
                spec.action_type == "reground"
                and recovery_step is not None
                and recovery_step.target is not None
            ):
                healed_step = step.model_copy(
                    update={"target": recovery_step.target}
                )
                continue
            if spec.action_type == "reground":
                continue

            if recovery_step is not None and self.executor is not None:
                exec_res = self.executor.execute_step(recovery_step, run_id=run_id)
                if not exec_res.executed:
                    self.store.record_recovery(eff_app, blocker, plan, success=False)
                    return RecoveryOutcome(
                        step_id=step.step_id,
                        blocker=blocker,
                        healed=False,
                        cached_hit=cached_hit,
                        attempt=attempt,
                        max_attempts=max_attempts,
                        plan=plan,
                        detail=f"Recovery blocked by policy: {exec_res.detail}",
                    )

        self.store.record_recovery(eff_app, blocker, plan, success=True)
        self._emit(
            EventTopic.RECOVERY_APPLIED,
            run_id,
            {
                "step_id": step.step_id,
                "blocker": blocker.value,
                "attempt": attempt,
                "max_attempts": max_attempts,
                "cached": cached_hit,
                "source": plan.source,
            },
        )
        return RecoveryOutcome(
            step_id=step.step_id,
            blocker=blocker,
            healed=True,
            cached_hit=cached_hit,
            attempt=attempt,
            max_attempts=max_attempts,
            plan=plan,
            resolved_step=healed_step or step,
            detail=f"Applied {plan.source} recovery for {blocker.value}.",
        )
