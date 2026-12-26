"""Hybrid Grounding Router: Tier-1 UIA fast path with automatic Tier-2 ROI VLM escalation."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from typing import Any

import cv2
import numpy as np
from PIL import Image
from pydantic import BaseModel, Field

from taskdive.bus import InMemoryEventBus
from taskdive.graph.prompts import build_grounding_prompt
from taskdive.graph.roi_grid import (
    ROICropSpec,
    compute_roi_crop_box,
    encode_roi_with_grid,
    grid_cell_to_normalized_center,
    normalized_box_to_screen,
)
from taskdive.graph.uia_tree import (
    UIATreeBuilder,
    UIATreeSnapshot,
    compute_relative_offset,
)
from taskdive.graph.vlm_client import LlamaServerClient
from taskdive.schemas import (
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    GroundSource,
    UIElementNode,
)

VLMGrounderFn = Callable[
    [str, bytes, ROICropSpec, str, Sequence[str]],
    dict[str, Any],
]


class GroundingResult(BaseModel):
    """Outcome of a single Hybrid Grounding Router resolution."""

    target: UIElementNode | None = None
    tier_used: GroundSource
    escalated_to_vlm: bool = False
    elapsed_ms: float = Field(ge=0.0)
    candidates: list[UIElementNode] = Field(default_factory=list)
    roi_crop_bounds: BoundingBox | None = None
    reason: str = ""


class LlamaVLMGrounder:
    """Default Tier-2 grounder calling local LlamaServerClient with ROI grid prompts."""

    def __init__(self, client: LlamaServerClient) -> None:
        self._client = client

    def __call__(
        self,
        target_description: str,
        image_png: bytes,
        spec: ROICropSpec,
        window_title: str,
        hints: Sequence[str],
    ) -> dict[str, Any]:
        bundle = build_grounding_prompt(
            target_description=target_description,
            spec=spec,
            window_title=window_title,
            hints=hints,
        )
        return self._client.complete_json(
            system_prompt=bundle.system_prompt,
            user_prompt=bundle.user_prompt,
            image_bytes=image_png,
        )


def _to_pil_rgb(frame: np.ndarray | Image.Image) -> Image.Image:
    if isinstance(frame, Image.Image):
        return frame.convert("RGB")
    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
    return Image.fromarray(rgb)


class HybridGroundingRouter:
    """Routes UI grounding requests through Tier-1 UIA first, then Tier-2 cropped VLM."""

    def __init__(
        self,
        uia_builder: UIATreeBuilder | None = None,
        vlm_grounder: VLMGrounderFn | None = None,
        bus: InMemoryEventBus | None = None,
        tier1_threshold: float = 0.75,
        max_roi_crop_px: int = 1024,
        roi_padding_px: int = 96,
    ) -> None:
        self.uia_builder = uia_builder or UIATreeBuilder()
        self.vlm_grounder = vlm_grounder
        self._bus = bus
        self.tier1_threshold = tier1_threshold
        self.max_roi_crop_px = max_roi_crop_px
        self.roi_padding_px = roi_padding_px

    def _emit_grounded(
        self,
        run_id: str | None,
        result: GroundingResult,
    ) -> None:
        if self._bus is None or not run_id or result.target is None:
            return
        self._bus.publish(
            ExecutionEvent(
                topic=EventTopic.TARGET_GROUNDED,
                run_id=run_id,
                source_agent="graph",
                payload={
                    "element_id": result.target.element_id,
                    "name": result.target.name,
                    "source": result.tier_used.value,
                    "escalated_to_vlm": result.escalated_to_vlm,
                    "elapsed_ms": result.elapsed_ms,
                    "confidence": result.target.confidence,
                },
            )
        )

    def ground(
        self,
        query: str,
        snapshot: UIATreeSnapshot,
        frame: np.ndarray | Image.Image | None = None,
        *,
        control_type: str | None = None,
        focus_hint: BoundingBox | None = None,
        hints: Sequence[str] = (),
        run_id: str | None = None,
        force_vlm: bool = False,
    ) -> GroundingResult:
        """Resolve query via Tier-1 UIA or escalate to Tier-2 cropped VLM."""
        start = time.perf_counter()

        candidates: list[UIElementNode] = []
        if not force_vlm:
            candidates = self.uia_builder.find_controls(
                snapshot,
                query,
                control_type=control_type,
            )
            if candidates and candidates[0].confidence >= self.tier1_threshold:
                top = candidates[0]
                if len(candidates) > 1 and candidates[1].confidence == top.confidence:
                    return GroundingResult(
                        tier_used=GroundSource.UIA_FAST_PATH,
                        elapsed_ms=(time.perf_counter() - start) * 1000,
                        candidates=candidates,
                        reason="Multiple controls match. Specify the panel.",
                    )
                elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
                result = GroundingResult(
                    target=top,
                    tier_used=GroundSource.UIA_FAST_PATH,
                    escalated_to_vlm=False,
                    elapsed_ms=elapsed_ms,
                    candidates=candidates,
                    reason="Resolved deterministically via Tier-1 UIA fast path.",
                )
                self._emit_grounded(run_id, result)
                return result

        if frame is None or self.vlm_grounder is None:
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
            return GroundingResult(
                target=None,
                tier_used=GroundSource.VLM_ROI_CROP,
                escalated_to_vlm=True,
                elapsed_ms=elapsed_ms,
                candidates=candidates,
                reason="Tier-1 UIA miss; Tier-2 VLM frame or grounder not provided.",
            )

        pil_img = _to_pil_rgb(frame)
        screen_w, screen_h = pil_img.size
        focus_box = focus_hint or snapshot.window.bounds
        crop_box = compute_roi_crop_box(
            screen_width=screen_w,
            screen_height=screen_h,
            focus_box=focus_box,
            padding_px=self.roi_padding_px,
            max_crop_px=self.max_roi_crop_px,
        )
        png_bytes, spec = encode_roi_with_grid(
            pil_img,
            crop_box=crop_box,
            max_side_px=self.max_roi_crop_px,
        )

        payload = self.vlm_grounder(
            query,
            png_bytes,
            spec,
            snapshot.window.title,
            hints,
        )

        if not bool(payload.get("found", False)):
            elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
            return GroundingResult(
                target=None,
                tier_used=GroundSource.VLM_ROI_CROP,
                escalated_to_vlm=True,
                elapsed_ms=elapsed_ms,
                candidates=candidates,
                roi_crop_bounds=spec.crop_box,
                reason=str(
                    payload.get("reason", "Target not found in Tier-2 ROI crop.")
                ),
            )

        screen_box = self._resolve_vlm_box(payload, spec)
        conf = max(0.0, min(1.0, float(payload.get("confidence", 0.8))))
        label = str(payload.get("label") or query).strip()
        ctype = str(payload.get("control_type") or control_type or "Custom").strip()

        node = UIElementNode(
            element_id=f"vlm-{abs(hash((label, screen_box.as_tuple()))) % 1_000_000}",
            name=label,
            control_type=ctype,
            bounds=screen_box,
            source=GroundSource.VLM_ROI_CROP,
            confidence=conf,
            relative_offset=compute_relative_offset(screen_box, snapshot.window.bounds),
            window_title=snapshot.window.title,
            properties={"grid_cell": payload.get("grid_cell", "")},
        )
        elapsed_ms = round((time.perf_counter() - start) * 1000.0, 3)
        result = GroundingResult(
            target=node,
            tier_used=GroundSource.VLM_ROI_CROP,
            escalated_to_vlm=True,
            elapsed_ms=elapsed_ms,
            candidates=[node, *candidates],
            roi_crop_bounds=spec.crop_box,
            reason=str(payload.get("reason", "Grounded via Tier-2 ROI crop VLM.")),
        )
        self._emit_grounded(run_id, result)
        return result

    @staticmethod
    def _resolve_vlm_box(payload: dict[str, Any], spec: ROICropSpec) -> BoundingBox:
        bbox = payload.get("bbox_1000")
        if isinstance(bbox, (list, tuple)) and len(bbox) == 4:
            x1, y1, x2, y2 = (float(v) for v in bbox)
            return normalized_box_to_screen(x1, y1, x2, y2, spec)

        cell = str(payload.get("grid_cell", "")).strip()
        if cell:
            nx, ny = grid_cell_to_normalized_center(
                cell,
                grid_cols=spec.grid_cols,
                grid_rows=spec.grid_rows,
            )
            return normalized_box_to_screen(
                max(0.0, nx - 40.0),
                max(0.0, ny - 25.0),
                min(1000.0, nx + 40.0),
                min(1000.0, ny + 25.0),
                spec,
            )

        return spec.crop_box
