"""Unit tests for HybridGroundingRouter: Tier-1 fast path & Tier-2 ROI escalation."""

from __future__ import annotations

import numpy as np

from taskdive.bus import InMemoryEventBus
from taskdive.config import TaskDiveConfig
from taskdive.graph.hybrid_router import HybridGroundingRouter
from taskdive.graph.uia_tree import UIATreeBuilder, WindowGeometry
from taskdive.schemas import BoundingBox, EventTopic, GroundSource
from tests.test_uia_graph import _MockControl


def _make_snapshot_and_frame() -> tuple[object, np.ndarray]:
    win = WindowGeometry(
        hwnd=42,
        title="Legacy Canvas App",
        class_name="CanvasWnd",
        bounds=BoundingBox(x=0, y=0, width=800, height=600),
        is_active=True,
    )
    root = _MockControl(
        Name="Legacy Canvas App",
        ControlTypeName="WindowControl",
        AutomationId="winMain",
        BoundingRectangle=(0, 0, 800, 600),
        children=[
            _MockControl(
                Name="Save Draft",
                ControlTypeName="ButtonControl",
                AutomationId="btnSaveDraft",
                BoundingRectangle=(40, 520, 160, 560),
            ),
            # Unlabelled canvas region
            _MockControl(
                Name="",
                ControlTypeName="PaneControl",
                AutomationId="",
                BoundingRectangle=(200, 100, 760, 500),
            ),
        ],
    )
    builder = UIATreeBuilder(root_provider=lambda _hwnd: (win, root))
    snapshot = builder.build_snapshot()
    frame = np.full((600, 800, 3), 240, dtype=np.uint8)
    return snapshot, frame


def test_hybrid_router_uses_tier1_uia_without_vlm_escalation() -> None:
    budget = TaskDiveConfig.load_budget()
    bus = InMemoryEventBus()
    vlm_called = False

    def _fail_if_called(*_args: object) -> dict[str, object]:
        nonlocal vlm_called
        vlm_called = True
        return {}

    snapshot, frame = _make_snapshot_and_frame()
    router = HybridGroundingRouter(vlm_grounder=_fail_if_called, bus=bus)

    result = router.ground("Save Draft", snapshot, frame, run_id="run-t1")
    assert vlm_called is False
    assert result.escalated_to_vlm is False
    assert result.tier_used == GroundSource.UIA_FAST_PATH
    assert result.target is not None
    assert result.target.element_id == "btnSaveDraft"
    assert result.elapsed_ms <= budget.tier1_uia_max_ms

    events = bus.history(topic=EventTopic.TARGET_GROUNDED, run_id="run-t1")
    assert len(events) == 1
    assert events[0].payload["escalated_to_vlm"] is False


def test_hybrid_router_escalates_to_tier2_roi_crop_on_unlabelled_target() -> None:
    budget = TaskDiveConfig.load_budget()
    bus = InMemoryEventBus()
    captured_specs = []

    def _mock_vlm(
        target_desc: str,
        image_png: bytes,
        spec: object,
        window_title: str,
        _hints: object,
    ) -> dict[str, object]:
        captured_specs.append((target_desc, len(image_png), spec, window_title))
        return {
            "found": True,
            "label": "Post Ledger Row",
            "control_type": "CustomButton",
            "bbox_1000": [400, 300, 600, 400],
            "grid_cell": "D3",
            "confidence": 0.91,
            "reason": "Visible inside ERP canvas.",
        }

    snapshot, frame = _make_snapshot_and_frame()
    router = HybridGroundingRouter(
        vlm_grounder=_mock_vlm,
        bus=bus,
        max_roi_crop_px=budget.max_roi_crop_px,
    )

    result = router.ground(
        "Post Ledger Row",
        snapshot,
        frame,
        focus_hint=BoundingBox(x=200, y=100, width=560, height=400),
        run_id="run-t2",
    )

    assert len(captured_specs) == 1
    assert result.escalated_to_vlm is True
    assert result.tier_used == GroundSource.VLM_ROI_CROP
    assert result.target is not None
    assert result.target.source == GroundSource.VLM_ROI_CROP
    assert result.target.name == "Post Ledger Row"
    assert result.target.relative_offset is not None
    assert result.roi_crop_bounds is not None
    assert result.roi_crop_bounds.width <= budget.max_roi_crop_px
    assert result.roi_crop_bounds.height <= budget.max_roi_crop_px

    events = bus.history(topic=EventTopic.TARGET_GROUNDED, run_id="run-t2")
    assert len(events) == 1
    assert events[0].payload["source"] == GroundSource.VLM_ROI_CROP.value


def test_hybrid_router_handles_tier2_grid_cell_fallback_and_miss() -> None:
    snapshot, frame = _make_snapshot_and_frame()

    miss_router = HybridGroundingRouter(
        vlm_grounder=lambda *_: {"found": False, "reason": "Not visible"}
    )
    miss = miss_router.ground("Missing Widget", snapshot, frame)
    assert miss.escalated_to_vlm is True
    assert miss.target is None

    grid_router = HybridGroundingRouter(
        vlm_grounder=lambda *_: {
            "found": True,
            "label": "Grid Cell Target",
            "grid_cell": "C4",
            "confidence": 0.85,
        }
    )
    hit = grid_router.ground("Grid Cell Target", snapshot, frame)
    assert hit.target is not None
    assert hit.target.bounds.width > 0
    assert hit.target.bounds.height > 0
