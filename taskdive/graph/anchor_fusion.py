"""Cross-Modal Anchor Fusion resilient to window moves, resizes, and DPI shifts."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from taskdive.graph.uia_tree import (
    WindowGeometry,
    compute_relative_offset,
    resolve_bounds_from_relative_offset,
)
from taskdive.schemas import BoundingBox, GroundSource, UIElementNode


class CrossModalAnchor(BaseModel):
    """Durable semantic + relative-offset anchor invariant across moves/DPI."""

    anchor_id: str = Field(default_factory=lambda: f"anc_{uuid4().hex[:8]}")
    semantic_name: str = ""
    control_type: str = "Unknown"
    window_title: str = ""
    app_signature: str = ""
    rel_x: float = Field(ge=0.0, le=1.0)
    rel_y: float = Field(ge=0.0, le=1.0)
    rel_w: float = Field(gt=0.0, le=1.0)
    rel_h: float = Field(gt=0.0, le=1.0)
    reference_dpi: float = Field(default=1.0, gt=0.0)
    source: GroundSource
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    uia_hints: dict[str, Any] = Field(default_factory=dict)


def bounding_box_iou(box_a: BoundingBox, box_b: BoundingBox) -> float:
    """Compute Intersection-over-Union in [0.0, 1.0] for two bounding boxes."""
    ix1 = max(box_a.x, box_b.x)
    iy1 = max(box_a.y, box_b.y)
    ix2 = min(box_a.right, box_b.right)
    iy2 = min(box_a.bottom, box_b.bottom)
    if ix2 <= ix1 or iy2 <= iy1:
        return 0.0
    inter = (ix2 - ix1) * (iy2 - iy1)
    union = box_a.area + box_b.area - inter
    return inter / union if union > 0 else 0.0


def box_contains_center(outer: BoundingBox, inner: BoundingBox) -> bool:
    """Return True if the center point of inner lies inside outer."""
    cx, cy = inner.center
    return outer.x <= cx <= outer.right and outer.y <= cy <= outer.bottom


def _window_signature(
    window: BoundingBox | WindowGeometry,
    window_title: str,
    app_signature: str,
    dpi_scale: float,
) -> tuple[BoundingBox, str, str, float]:
    """Normalize window bounds, title, signature, and DPI scale inputs."""
    if isinstance(window, WindowGeometry):
        return (
            window.bounds,
            window_title or window.title,
            app_signature or window.class_name or window.title,
            window.dpi_scale if dpi_scale == 1.0 else dpi_scale,
        )
    return (window, window_title, app_signature or window_title, dpi_scale)


class AnchorFusionEngine:
    """Fuses Tier-1 UIA and Tier-2 VLM nodes into resilient CrossModalAnchors."""

    def __init__(self, iou_agreement_threshold: float = 0.25) -> None:
        self.iou_agreement_threshold = iou_agreement_threshold

    def create_anchor(
        self,
        node: UIElementNode,
        window: BoundingBox | WindowGeometry,
        window_title: str = "",
        app_signature: str = "",
        dpi_scale: float = 1.0,
    ) -> CrossModalAnchor:
        """Create a normalized CrossModalAnchor relative to window geometry."""
        win_bounds, eff_title, eff_app, eff_dpi = _window_signature(
            window, window_title, app_signature, dpi_scale
        )
        rel_x, rel_y = compute_relative_offset(node.bounds, win_bounds)
        rel_w = min(1.0, max(1e-4, node.bounds.width / float(win_bounds.width)))
        rel_h = min(1.0, max(1e-4, node.bounds.height / float(win_bounds.height)))

        return CrossModalAnchor(
            semantic_name=node.name or node.element_id,
            control_type=node.control_type,
            window_title=eff_title,
            app_signature=eff_app,
            rel_x=rel_x,
            rel_y=rel_y,
            rel_w=round(rel_w, 6),
            rel_h=round(rel_h, 6),
            reference_dpi=eff_dpi,
            source=node.source,
            confidence=node.confidence,
            uia_hints=dict(node.properties),
        )

    def project_to_window(
        self,
        anchor: CrossModalAnchor,
        new_window: BoundingBox | WindowGeometry,
    ) -> BoundingBox:
        """Project anchor relative ratios into a moved, resized, or rescaled window."""
        win_bounds = (
            new_window.bounds
            if isinstance(new_window, WindowGeometry)
            else new_window
        )
        proj_w = max(1, min(win_bounds.width, round(anchor.rel_w * win_bounds.width)))
        proj_h = max(
            1, min(win_bounds.height, round(anchor.rel_h * win_bounds.height))
        )
        raw_box = resolve_bounds_from_relative_offset(
            (anchor.rel_x, anchor.rel_y),
            win_bounds,
            width=proj_w,
            height=proj_h,
        )
        clamped_x = max(
            win_bounds.x, min(win_bounds.right - raw_box.width, raw_box.x)
        )
        clamped_y = max(
            win_bounds.y, min(win_bounds.bottom - raw_box.height, raw_box.y)
        )
        return BoundingBox(
            x=max(0, clamped_x),
            y=max(0, clamped_y),
            width=raw_box.width,
            height=raw_box.height,
        )

    def fuse(
        self,
        uia_node: UIElementNode | None,
        vlm_node: UIElementNode | None,
        window: BoundingBox | WindowGeometry,
        window_title: str = "",
        app_signature: str = "",
        dpi_scale: float = 1.0,
    ) -> tuple[UIElementNode, CrossModalAnchor]:
        """Fuse Tier-1 UIA and Tier-2 VLM detections into one unified node & anchor."""
        if uia_node is None and vlm_node is None:
            raise ValueError("At least one of uia_node or vlm_node must be provided.")

        win_bounds, eff_title, eff_app, eff_dpi = _window_signature(
            window, window_title, app_signature, dpi_scale
        )

        if uia_node is None:
            assert vlm_node is not None
            fused = vlm_node.model_copy(
                update={
                    "relative_offset": compute_relative_offset(
                        vlm_node.bounds, win_bounds
                    ),
                    "window_title": vlm_node.window_title or eff_title,
                }
            )
            return fused, self.create_anchor(
                fused, win_bounds, eff_title, eff_app, eff_dpi
            )

        if vlm_node is None:
            fused = uia_node.model_copy(
                update={
                    "relative_offset": compute_relative_offset(
                        uia_node.bounds, win_bounds
                    ),
                    "window_title": uia_node.window_title or eff_title,
                }
            )
            return fused, self.create_anchor(
                fused, win_bounds, eff_title, eff_app, eff_dpi
            )

        iou = bounding_box_iou(uia_node.bounds, vlm_node.bounds)
        centers_align = box_contains_center(
            uia_node.bounds, vlm_node.bounds
        ) or box_contains_center(vlm_node.bounds, uia_node.bounds)
        agreed = iou >= self.iou_agreement_threshold or centers_align

        merged_props = {**vlm_node.properties, **uia_node.properties}
        if agreed:
            blended_conf = min(
                1.0, round(max(uia_node.confidence, vlm_node.confidence) + 0.05, 4)
            )
            merged_props["fusion"] = "cross_modal_agreed"
            merged_props["iou"] = round(iou, 4)
            chosen_bounds = uia_node.bounds
            chosen_source = uia_node.source
        else:
            merged_props["fusion"] = "cross_modal_resolved"
            merged_props["iou"] = round(iou, 4)
            if vlm_node.confidence > uia_node.confidence:
                chosen_bounds = vlm_node.bounds
                chosen_source = vlm_node.source
                blended_conf = vlm_node.confidence
                merged_props["alternate_bounds"] = uia_node.bounds.as_tuple()
            else:
                chosen_bounds = uia_node.bounds
                chosen_source = uia_node.source
                blended_conf = uia_node.confidence
                merged_props["alternate_bounds"] = vlm_node.bounds.as_tuple()

        fused_node = UIElementNode(
            element_id=uia_node.element_id,
            name=uia_node.name or vlm_node.name,
            control_type=(
                uia_node.control_type
                if uia_node.control_type != "Unknown"
                else vlm_node.control_type
            ),
            bounds=chosen_bounds,
            source=chosen_source,
            confidence=blended_conf,
            relative_offset=compute_relative_offset(chosen_bounds, win_bounds),
            window_title=eff_title or uia_node.window_title or vlm_node.window_title,
            properties=merged_props,
        )
        anchor = self.create_anchor(
            fused_node, win_bounds, eff_title, eff_app, eff_dpi
        )
        return fused_node, anchor


class AnchorRegistry:
    """In-memory and JSON-serializable store of CrossModalAnchors."""

    def __init__(self) -> None:
        self._anchors: dict[tuple[str, str], CrossModalAnchor] = {}
        self._engine = AnchorFusionEngine()

    def register(
        self,
        anchor: CrossModalAnchor,
        semantic_key: str | None = None,
    ) -> None:
        """Store or update an anchor keyed by (app_signature, semantic_key)."""
        app_key = anchor.app_signature.strip().lower()
        name_key = (semantic_key or anchor.semantic_name).strip().lower()
        self._anchors[(app_key, name_key)] = anchor

    def lookup(
        self,
        app_signature: str,
        query: str,
        min_fuzzy_score: float = 70.0,
    ) -> CrossModalAnchor | None:
        """Find exact or fuzzy matching anchor for app_signature and query."""
        app_key = app_signature.strip().lower()
        q_key = query.strip().lower()
        if (app_key, q_key) in self._anchors:
            return self._anchors[(app_key, q_key)]

        best_anchor: CrossModalAnchor | None = None
        best_score = min_fuzzy_score
        for (stored_app, stored_name), anchor in self._anchors.items():
            if app_key and stored_app and stored_app != app_key:
                continue
            score = float(fuzz.token_sort_ratio(q_key, stored_name))
            if score >= best_score:
                best_score = score
                best_anchor = anchor
        return best_anchor

    def resolve_node(
        self,
        app_signature: str,
        query: str,
        new_window: BoundingBox | WindowGeometry,
        element_id: str | None = None,
    ) -> UIElementNode | None:
        """Re-project a stored anchor onto new_window geometry as a UIElementNode."""
        anchor = self.lookup(app_signature, query)
        if anchor is None:
            return None
        bounds = self._engine.project_to_window(anchor, new_window)
        win_title = (
            new_window.title
            if isinstance(new_window, WindowGeometry)
            else anchor.window_title
        )
        return UIElementNode(
            element_id=element_id or anchor.anchor_id,
            name=anchor.semantic_name,
            control_type=anchor.control_type,
            bounds=bounds,
            source=anchor.source,
            confidence=anchor.confidence,
            relative_offset=(anchor.rel_x, anchor.rel_y),
            window_title=win_title,
            properties={**anchor.uia_hints, "anchor_id": anchor.anchor_id},
        )

    def save(self, path: Path) -> None:
        """Serialize registered anchors to JSON on disk."""
        path.parent.mkdir(parents=True, exist_ok=True)
        payload = [
            {
                "app_key": app_key,
                "semantic_key": name_key,
                "anchor": anchor.model_dump(mode="json"),
            }
            for (app_key, name_key), anchor in sorted(self._anchors.items())
        ]
        path.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> AnchorRegistry:
        """Load AnchorRegistry from a JSON snapshot file."""
        registry = cls()
        if not path.is_file():
            return registry
        items = json.loads(path.read_text(encoding="utf-8"))
        for entry in items:
            anchor = CrossModalAnchor.model_validate(entry["anchor"])
            registry.register(anchor, semantic_key=entry.get("semantic_key"))
        return registry
