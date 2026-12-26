"""ROI-Scoped SSIM and UIA Property Delta state verification."""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np
from skimage.metrics import structural_similarity as ssim

from taskdive.bus import InMemoryEventBus
from taskdive.enclave.capture import CapturedFrame, extract_roi_crop
from taskdive.schemas import (
    BlockerClass,
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    PlannedStep,
    UIElementNode,
    VerificationOutcome,
)


def compute_roi_ssim(
    before_frame: CapturedFrame | np.ndarray,
    after_frame: CapturedFrame | np.ndarray,
    roi_bounds: BoundingBox,
) -> float:
    """Compute Structural Similarity (SSIM) strictly within roi_bounds."""
    before_crop = extract_roi_crop(before_frame, roi_bounds, padding=0, max_dim=0)
    after_crop = extract_roi_crop(after_frame, roi_bounds, padding=0, max_dim=0)

    before_gray = (
        cv2.cvtColor(before_crop.image_bgr, cv2.COLOR_BGR2GRAY)
        if before_crop.image_bgr.ndim == 3
        else before_crop.image_bgr
    )
    after_gray = (
        cv2.cvtColor(after_crop.image_bgr, cv2.COLOR_BGR2GRAY)
        if after_crop.image_bgr.ndim == 3
        else after_crop.image_bgr
    )

    if before_gray.shape != after_gray.shape:
        after_gray = cv2.resize(
            after_gray,
            (before_gray.shape[1], before_gray.shape[0]),
            interpolation=cv2.INTER_AREA,
        )

    min_side = min(before_gray.shape[0], before_gray.shape[1])
    if min_side < 3:
        diff = np.mean(
            np.abs(before_gray.astype(np.float32) - after_gray.astype(np.float32))
        )
        return round(max(-1.0, min(1.0, 1.0 - diff / 255.0)), 6)

    win_size = min(7, min_side if min_side % 2 == 1 else min_side - 1)
    win_size = max(3, win_size)
    score = float(ssim(before_gray, after_gray, data_range=255, win_size=win_size))
    return round(max(-1.0, min(1.0, score)), 6)


def _large_roi_text_changed(
    before_frame: CapturedFrame | np.ndarray,
    after_frame: CapturedFrame | np.ndarray,
    roi_bounds: BoundingBox,
) -> bool:
    before_crop = extract_roi_crop(before_frame, roi_bounds, padding=0, max_dim=0)
    after_crop = extract_roi_crop(after_frame, roi_bounds, padding=0, max_dim=0)
    b_gray = (
        cv2.cvtColor(before_crop.image_bgr, cv2.COLOR_BGR2GRAY)
        if before_crop.image_bgr.ndim == 3
        else before_crop.image_bgr
    )
    a_gray = (
        cv2.cvtColor(after_crop.image_bgr, cv2.COLOR_BGR2GRAY)
        if after_crop.image_bgr.ndim == 3
        else after_crop.image_bgr
    )
    if b_gray.shape != a_gray.shape:
        return True
    diff = cv2.absdiff(b_gray, a_gray)
    return int(np.count_nonzero(diff > 20)) >= 12


def compute_uia_delta(
    before_node: UIElementNode | None,
    after_node: UIElementNode | None,
    *,
    before_focus_id: str | None = None,
    after_focus_id: str | None = None,
) -> dict[str, Any]:
    """Compute property deltas (Name, Value, IsEnabled, focus) for a target control."""
    delta: dict[str, Any] = {}

    if before_node is not None and after_node is not None:
        if before_node.name != after_node.name:
            delta["Name"] = {"before": before_node.name, "after": after_node.name}

        before_val = before_node.properties.get("value")
        after_val = after_node.properties.get("value")
        if before_val != after_val:
            delta["Value"] = {"before": before_val, "after": after_val}

        before_enabled = before_node.properties.get("is_enabled")
        after_enabled = after_node.properties.get("is_enabled")
        if before_enabled != after_enabled:
            delta["IsEnabled"] = {"before": before_enabled, "after": after_enabled}

    if before_focus_id != after_focus_id:
        delta["focus"] = {"before": before_focus_id, "after": after_focus_id}

    return delta


class StateVerifier:
    """Verifies post-action UI transitions via ROI-Scoped SSIM and UIA deltas."""

    def __init__(
        self,
        bus: InMemoryEventBus | None = None,
        ssim_change_threshold: float = 0.985,
    ) -> None:
        self._bus = bus
        self.ssim_change_threshold = ssim_change_threshold

    def verify_step(
        self,
        step: PlannedStep,
        before_frame: CapturedFrame | np.ndarray,
        after_frame: CapturedFrame | np.ndarray,
        *,
        before_node: UIElementNode | None = None,
        after_node: UIElementNode | None = None,
        before_focus_id: str | None = None,
        after_focus_id: str | None = None,
        roi_override: BoundingBox | None = None,
        run_id: str | None = None,
    ) -> VerificationOutcome:
        """Verify whether executing step produced an observable ROI or UIA delta."""
        roi = roi_override or (step.target.bounds if step.target is not None else None)
        if roi is None:
            return VerificationOutcome(
                step_id=step.step_id,
                passed=False,
                roi_ssim=1.0,
                uia_delta={},
                blocker=BlockerClass.UNKNOWN,
                detail="Missing target ROI bounds for state verification.",
            )

        roi_ssim = compute_roi_ssim(before_frame, after_frame, roi)
        uia_delta = compute_uia_delta(
            before_node or step.target,
            after_node,
            before_focus_id=before_focus_id,
            after_focus_id=after_focus_id,
        )

        action = step.action_type.strip().lower()
        is_read_only = action in {"read", "inspect", "noop"}
        visual_changed = roi_ssim < self.ssim_change_threshold
        if (
            not visual_changed
            and action in {"type", "input", "fill", "enter_text"}
            and roi.area > 50_000
            and step.sanitized_payload
        ):
            visual_changed = _large_roi_text_changed(before_frame, after_frame, roi)
        uia_changed = bool(uia_delta)
        passed = is_read_only or visual_changed or uia_changed

        blocker: BlockerClass | None = None if passed else BlockerClass.SPINNER_WAIT
        detail = (
            "Read-only step verified."
            if is_read_only
            else (
                f"Transition verified (roi_ssim={roi_ssim:.4f}, uia_keys={list(uia_delta)})."
                if passed
                else f"No observable ROI/UIA delta (roi_ssim={roi_ssim:.4f})."
            )
        )

        outcome = VerificationOutcome(
            step_id=step.step_id,
            passed=passed,
            roi_ssim=roi_ssim,
            uia_delta=uia_delta,
            blocker=blocker,
            detail=detail,
        )

        if self._bus is not None and run_id:
            topic = EventTopic.STATE_VERIFIED if passed else EventTopic.BLOCKER_DETECTED
            self._bus.publish(
                ExecutionEvent(
                    topic=topic,
                    run_id=run_id,
                    source_agent="verifier",
                    payload={
                        "step_id": step.step_id,
                        "passed": passed,
                        "roi_ssim": roi_ssim,
                        "uia_delta": uia_delta,
                        "blocker": blocker.value if blocker else None,
                    },
                )
            )

        return outcome
