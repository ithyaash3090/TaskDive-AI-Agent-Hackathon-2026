"""Unit tests for ROI coordinate-grid encoding and VLM prompt templates."""

from __future__ import annotations

import io

import pytest
from PIL import Image

from taskdive.graph import (
    ROICropSpec,
    build_grounding_prompt,
    build_planning_prompt,
    build_recovery_prompt,
    compute_roi_crop_box,
    encode_roi_with_grid,
    grid_cell_to_normalized_center,
    normalized_box_to_screen,
    normalized_to_screen_point,
)
from taskdive.schemas import (
    BlockerClass,
    BoundingBox,
    GroundSource,
    RiskTier,
    UIElementNode,
)


def test_compute_roi_crop_box_clamps_and_respects_budget() -> None:
    focus = BoundingBox(x=20, y=15, width=100, height=50)
    crop = compute_roi_crop_box(
        screen_width=1920,
        screen_height=1080,
        focus_box=focus,
        padding_px=96,
        max_crop_px=1024,
    )
    assert crop.x == 0
    assert crop.y == 0
    assert crop.width <= 1024
    assert crop.height <= 1024
    assert crop.right >= focus.right
    assert crop.bottom >= focus.bottom

    large_focus = BoundingBox(x=100, y=100, width=1400, height=900)
    capped = compute_roi_crop_box(1920, 1080, large_focus, max_crop_px=1024)
    assert capped.width == 1024
    assert capped.height == 1024


def test_encode_roi_with_grid_downscales_and_maps_coordinates() -> None:
    img = Image.new("RGB", (1920, 1080), color=(246, 247, 250))
    crop_box = BoundingBox(x=400, y=200, width=1200, height=800)

    png_bytes, spec = encode_roi_with_grid(
        img, crop_box=crop_box, max_side_px=600, grid_cols=8, grid_rows=8
    )
    assert png_bytes.startswith(b"\x89PNG")
    assert spec.encoded_width == 600
    assert spec.encoded_height == 400
    assert spec.scale_factor == pytest.approx(0.5)

    decoded = Image.open(io.BytesIO(png_bytes))
    assert decoded.size == (600, 400)

    cx, cy = normalized_to_screen_point(500.0, 500.0, spec)
    assert (cx, cy) == (1000, 600)

    screen_box = normalized_box_to_screen(250.0, 250.0, 750.0, 750.0, spec)
    assert screen_box == BoundingBox(x=700, y=400, width=600, height=400)


def test_grid_cell_to_normalized_center_round_trip() -> None:
    nx, ny = grid_cell_to_normalized_center("A1", grid_cols=8, grid_rows=8)
    assert nx == pytest.approx(62.5)
    assert ny == pytest.approx(62.5)

    nx_h8, ny_h8 = grid_cell_to_normalized_center("H8", grid_cols=8, grid_rows=8)
    assert nx_h8 == pytest.approx(937.5)
    assert ny_h8 == pytest.approx(937.5)

    with pytest.raises(ValueError):
        grid_cell_to_normalized_center("Z99", grid_cols=8, grid_rows=8)


def test_prompt_builders_enforce_contracts_and_tokens() -> None:
    spec = ROICropSpec(
        screen_width=1920,
        screen_height=1080,
        crop_box=BoundingBox(x=100, y=100, width=800, height=600),
        encoded_width=800,
        encoded_height=600,
        scale_factor=1.0,
    )
    grounding = build_grounding_prompt(
        "Submit button inside ERP grid",
        spec=spec,
        window_title="Legacy ERP",
        hints=("bottom-right footer",),
    )
    assert "8x8" in grounding.system_prompt
    assert "bbox_1000" in grounding.system_prompt
    assert "Legacy ERP" in grounding.user_prompt

    node = UIElementNode(
        element_id="txt_email",
        name="Vendor [EMAIL_1]",
        control_type="Edit",
        bounds=BoundingBox(x=120, y=140, width=200, height=32),
        source=GroundSource.UIA_FAST_PATH,
    )
    planning = build_planning_prompt("Send invoice to [EMAIL_1]", [node], "ERP")
    for tier in RiskTier:
        assert tier.value in planning.system_prompt
    assert "[EMAIL_1]" in planning.user_prompt

    recovery = build_recovery_prompt("Click Save", blocker_hint="Session timeout modal")
    for blocker in BlockerClass:
        assert blocker.value in recovery.system_prompt
    assert "Session timeout modal" in recovery.user_prompt
