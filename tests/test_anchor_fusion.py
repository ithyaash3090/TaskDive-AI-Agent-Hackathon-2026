"""Unit tests for Cross-Modal Anchor Fusion and DPI/window-shift invariance."""

from __future__ import annotations

from pathlib import Path

import pytest

from taskdive import BoundingBox, GroundSource, UIElementNode
from taskdive.graph import (
    AnchorFusionEngine,
    AnchorRegistry,
    WindowGeometry,
    bounding_box_iou,
)


def test_anchor_projection_survives_window_move_resize_and_dpi_shift() -> None:
    engine = AnchorFusionEngine()
    orig_window = WindowGeometry(
        hwnd=101,
        title="Billing ERP",
        class_name="ERPFrame",
        bounds=BoundingBox(x=100, y=50, width=1000, height=800),
        dpi_scale=1.0,
    )
    submit_btn = UIElementNode(
        element_id="btn_submit",
        name="Submit Invoice",
        control_type="Button",
        bounds=BoundingBox(x=850, y=730, width=100, height=40),
        source=GroundSource.VLM_ROI_CROP,
        confidence=0.92,
    )

    anchor = engine.create_anchor(submit_btn, orig_window)
    assert anchor.rel_x == pytest.approx(0.8, abs=1e-4)
    assert anchor.rel_y == pytest.approx(0.875, abs=1e-4)

    moved_resized_dpi_window = WindowGeometry(
        hwnd=101,
        title="Billing ERP",
        class_name="ERPFrame",
        bounds=BoundingBox(x=300, y=120, width=1500, height=1200),
        dpi_scale=1.5,
    )
    projected = engine.project_to_window(anchor, moved_resized_dpi_window)
    assert projected.center == (300 + 1200, 120 + 1050)
    assert projected.width == 150
    assert projected.height == 60


def test_fuse_merges_agreed_and_resolves_disagreed_modalities() -> None:
    engine = AnchorFusionEngine()
    win_box = BoundingBox(x=0, y=0, width=1000, height=800)

    uia_node = UIElementNode(
        element_id="uia_save",
        name="Save Draft",
        control_type="Button",
        bounds=BoundingBox(x=400, y=600, width=100, height=40),
        source=GroundSource.UIA_FAST_PATH,
        confidence=0.95,
        properties={"automation_id": "SaveBtn"},
    )
    vlm_agreed = UIElementNode(
        element_id="vlm_save",
        name="Save",
        control_type="Button",
        bounds=BoundingBox(x=405, y=602, width=95, height=38),
        source=GroundSource.VLM_ROI_CROP,
        confidence=0.90,
        properties={"grid_cell": "D7"},
    )
    assert bounding_box_iou(uia_node.bounds, vlm_agreed.bounds) > 0.8

    fused, anchor = engine.fuse(
        uia_node, vlm_agreed, win_box, window_title="Notes", app_signature="notes.exe"
    )
    assert fused.element_id == "uia_save"
    assert fused.properties["fusion"] == "cross_modal_agreed"
    assert fused.confidence == 1.0
    assert fused.relative_offset is not None
    assert anchor.app_signature == "notes.exe"

    vlm_disagreed = UIElementNode(
        element_id="vlm_real_target",
        name="Save",
        control_type="Button",
        bounds=BoundingBox(x=750, y=620, width=110, height=42),
        source=GroundSource.VLM_ROI_CROP,
        confidence=0.98,
    )
    resolved, _ = engine.fuse(uia_node, vlm_disagreed, win_box)
    assert resolved.properties["fusion"] == "cross_modal_resolved"
    assert resolved.bounds == vlm_disagreed.bounds
    assert resolved.properties["alternate_bounds"] == uia_node.bounds.as_tuple()


def test_anchor_registry_persists_and_resolves_fuzzy_matches(tmp_path: Path) -> None:
    engine = AnchorFusionEngine()
    win = BoundingBox(x=50, y=50, width=800, height=600)
    node = UIElementNode(
        element_id="btn_reconcile",
        name="Reconcile Totals",
        control_type="Button",
        bounds=BoundingBox(x=650, y=530, width=120, height=40),
        source=GroundSource.VLM_ROI_CROP,
        confidence=0.91,
    )
    anchor = engine.create_anchor(
        node, win, window_title="Ledger", app_signature="ledger_erp"
    )

    registry = AnchorRegistry()
    registry.register(anchor)
    cache_file = tmp_path / "anchors.json"
    registry.save(cache_file)

    reloaded = AnchorRegistry.load(cache_file)
    resolved = reloaded.resolve_node(
        "ledger_erp",
        "reconcile totals",
        new_window=BoundingBox(x=200, y=100, width=1600, height=1200),
    )
    assert resolved is not None
    assert resolved.name == "Reconcile Totals"
    assert resolved.bounds.width == 240
    assert resolved.bounds.height == 80
