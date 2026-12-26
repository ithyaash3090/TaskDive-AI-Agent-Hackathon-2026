"""Tier-2 Selective Cropped Vision Grounder routing ROI tiles to local VLM."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any
from uuid import uuid4

import cv2
import numpy as np
from PIL import Image
from pydantic import BaseModel, Field

from taskdive.bus import InMemoryEventBus
from taskdive.config import VLMConfig
from taskdive.graph.prompts import build_grounding_prompt
from taskdive.graph.roi_grid import (
    ROICropSpec,
    compute_roi_crop_box,
    encode_roi_with_grid,
    grid_cell_to_normalized_center,
    normalized_box_to_screen,
    normalized_to_screen_point,
)
from taskdive.graph.vlm_client import LlamaServerClient
from taskdive.schemas import (
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    GroundSource,
    UIElementNode,
)


class VLMGroundResponse(BaseModel):
    """Structured JSON schema expected from Qwen3-VL-4B-Instruct grounding."""

    found: bool
    label: str = ""
    control_type: str = "Unknown"
    bbox_1000: list[float] | None = None
    grid_cell: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    reason: str = ""


class VisionGroundingOutcome(BaseModel):
    """Result returned by Tier-2 CroppedVisionGrounder."""

    found: bool
    node: UIElementNode | None = None
    crop_box: BoundingBox
    latency_ms: float = Field(ge=0.0)
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    grid_cell: str = ""
    reason: str = ""


def _to_pil_rgb(image: Image.Image | np.ndarray) -> Image.Image:
    """Convert PIL Image or OpenCV BGR ndarray into RGB PIL Image."""
    if isinstance(image, Image.Image):
        return image.convert("RGB")
    if not isinstance(image, np.ndarray) or image.ndim < 2:
        raise ValueError("Expected PIL.Image.Image or 2D/3D numpy BGR ndarray.")
    if image.ndim == 2:
        rgb = cv2.cvtColor(image, cv2.COLOR_GRAY2RGB)
    elif image.shape[2] == 4:
        rgb = cv2.cvtColor(image, cv2.COLOR_BGRA2RGB)
    else:
        rgb = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
    return Image.fromarray(rgb)


def _compute_relative_offset(
    node_box: BoundingBox,
    window_bounds: BoundingBox | None,
) -> tuple[float, float] | None:
    """Compute normalized center offset inside window_bounds when available."""
    if window_bounds is None or window_bounds.width <= 0 or window_bounds.height <= 0:
        return None
    cx, cy = node_box.center
    rel_x = (cx - window_bounds.x) / window_bounds.width
    rel_y = (cy - window_bounds.y) / window_bounds.height
    return (round(max(0.0, min(1.0, rel_x)), 4), round(max(0.0, min(1.0, rel_y)), 4))


def _resolve_screen_box(
    resp: VLMGroundResponse,
    spec: ROICropSpec,
) -> BoundingBox | None:
    """Resolve bbox_1000 or fallback grid_cell coordinates back to screen space."""
    if resp.bbox_1000 is not None and len(resp.bbox_1000) == 4:
        x1, y1, x2, y2 = (float(v) for v in resp.bbox_1000)
        return normalized_box_to_screen(x1, y1, x2, y2, spec)

    if resp.grid_cell.strip():
        try:
            nx, ny = grid_cell_to_normalized_center(
                resp.grid_cell,
                grid_cols=spec.grid_cols,
                grid_rows=spec.grid_rows,
            )
        except ValueError:
            return None
        cx, cy = normalized_to_screen_point(nx, ny, spec)
        cell_w = max(8, spec.crop_box.width // spec.grid_cols)
        cell_h = max(8, spec.crop_box.height // spec.grid_rows)
        left = max(spec.crop_box.x, cx - cell_w // 2)
        top = max(spec.crop_box.y, cy - cell_h // 2)
        return BoundingBox(
            x=left,
            y=top,
            width=min(cell_w, max(1, spec.crop_box.right - left)),
            height=min(cell_h, max(1, spec.crop_box.bottom - top)),
        )

    return None


class CroppedVisionGrounder:
    """Tier-2 selective ROI crop grounder powered by local Qwen3-VL-4B-Instruct."""

    def __init__(
        self,
        client: LlamaServerClient | None = None,
        config: VLMConfig | None = None,
        bus: InMemoryEventBus | None = None,
    ) -> None:
        self.config = config or (client.config if client is not None else VLMConfig())
        self._owns_client = client is None
        self.client = client or LlamaServerClient(self.config)
        self._bus = bus

    def __enter__(self) -> CroppedVisionGrounder:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Close owned LlamaServerClient if created internally."""
        if self._owns_client:
            self.client.close()

    def ground(
        self,
        image: Image.Image | np.ndarray,
        target_description: str,
        focus_box: BoundingBox | None = None,
        window_bounds: BoundingBox | None = None,
        window_title: str = "",
        hints: Sequence[str] = (),
        padding_px: int = 96,
        grid_cols: int = 8,
        grid_rows: int = 8,
        run_id: str | None = None,
        step_id: str | None = None,
        element_id: str | None = None,
    ) -> VisionGroundingOutcome:
        """Crop ROI, overlay coordinate grid, and resolve element via local VLM."""
        if not target_description.strip():
            raise ValueError("target_description must not be empty.")

        pil_rgb = _to_pil_rgb(image)
        screen_w, screen_h = pil_rgb.size
        anchor_region = focus_box or window_bounds
        if anchor_region is not None:
            crop_box = compute_roi_crop_box(
                screen_width=screen_w,
                screen_height=screen_h,
                focus_box=anchor_region,
                padding_px=padding_px,
                max_crop_px=self.config.max_roi_crop_px,
            )
        else:
            crop_box = BoundingBox(
                x=0,
                y=0,
                width=min(screen_w, self.config.max_roi_crop_px),
                height=min(screen_h, self.config.max_roi_crop_px),
            )

        png_bytes, spec = encode_roi_with_grid(
            pil_rgb,
            crop_box=crop_box,
            max_side_px=self.config.max_roi_crop_px,
            grid_cols=grid_cols,
            grid_rows=grid_rows,
        )
        prompt = build_grounding_prompt(
            target_description=target_description,
            spec=spec,
            window_title=window_title,
            hints=hints,
        )
        parsed, completion = self.client.infer_typed(
            VLMGroundResponse,
            system_prompt=prompt.system_prompt,
            user_prompt=prompt.user_prompt,
            image_bytes=png_bytes,
        )

        resolved_box = _resolve_screen_box(parsed, spec) if parsed.found else None
        if not parsed.found or resolved_box is None:
            return VisionGroundingOutcome(
                found=False,
                node=None,
                crop_box=spec.crop_box,
                latency_ms=completion.latency_ms,
                confidence=0.0,
                grid_cell=parsed.grid_cell,
                reason=parsed.reason or "Target not found in cropped ROI.",
            )

        rel_offset = _compute_relative_offset(resolved_box, window_bounds)
        node_props: dict[str, Any] = {
            "grid_cell": parsed.grid_cell,
            "roi_crop": spec.crop_box.as_tuple(),
            "latency_ms": completion.latency_ms,
        }
        node = UIElementNode(
            element_id=element_id or f"vlm_{uuid4().hex[:8]}",
            name=parsed.label or target_description,
            control_type=parsed.control_type or "Unknown",
            bounds=resolved_box,
            source=GroundSource.VLM_ROI_CROP,
            confidence=parsed.confidence,
            relative_offset=rel_offset,
            window_title=window_title,
            properties=node_props,
        )

        if self._bus is not None and run_id:
            payload: dict[str, Any] = {
                "element_id": node.element_id,
                "source": node.source.value,
                "confidence": node.confidence,
                "bounds": node.bounds.model_dump(),
                "latency_ms": completion.latency_ms,
            }
            if step_id:
                payload["step_id"] = step_id
            self._bus.publish(
                ExecutionEvent(
                    topic=EventTopic.TARGET_GROUNDED,
                    run_id=run_id,
                    source_agent="graph",
                    payload=payload,
                )
            )

        return VisionGroundingOutcome(
            found=True,
            node=node,
            crop_box=spec.crop_box,
            latency_ms=completion.latency_ms,
            confidence=parsed.confidence,
            grid_cell=parsed.grid_cell,
            reason=parsed.reason,
        )
