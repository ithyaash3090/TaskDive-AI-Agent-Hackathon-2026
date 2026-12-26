"""Unit tests for the Tier-2 CroppedVisionGrounder."""

from __future__ import annotations

import json

import httpx
import numpy as np
import pytest
from PIL import Image

from taskdive import BoundingBox, EventTopic, GroundSource, InMemoryEventBus, VLMConfig
from taskdive.graph import CroppedVisionGrounder, LlamaServerClient


def _mock_client(content_obj: dict) -> LlamaServerClient:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        body = json.loads(request.content.decode("utf-8"))
        assert body["response_format"] == {"type": "json_object"}
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(content_obj)}}]},
        )

    return LlamaServerClient(
        VLMConfig(max_roi_crop_px=800),
        transport=httpx.MockTransport(handler),
    )


def test_ground_resolves_bbox_and_emits_event() -> None:
    client = _mock_client(
        {
            "found": True,
            "label": "Post Invoice",
            "control_type": "Button",
            "bbox_1000": [500, 500, 750, 750],
            "grid_cell": "E5",
            "confidence": 0.94,
            "reason": "Visible inside ERP footer",
        }
    )
    bus = InMemoryEventBus()
    events = []
    bus.subscribe(EventTopic.TARGET_GROUNDED, events.append)

    bgr = np.full((600, 800, 3), 240, dtype=np.uint8)
    win_box = BoundingBox(x=100, y=50, width=600, height=400)

    with client, CroppedVisionGrounder(client=client, bus=bus) as grounder:
        outcome = grounder.ground(
            image=bgr,
            target_description="Post Invoice button",
            focus_box=BoundingBox(x=200, y=150, width=400, height=200),
            window_bounds=win_box,
            window_title="Legacy ERP",
            padding_px=100,
            run_id="run-42",
            step_id="step-2",
            element_id="erp_post_btn",
        )

    assert outcome.found is True
    assert outcome.node is not None
    assert outcome.node.element_id == "erp_post_btn"
    assert outcome.node.source == GroundSource.VLM_ROI_CROP
    assert outcome.node.confidence == pytest.approx(0.94)
    assert outcome.node.relative_offset is not None
    assert 0.0 <= outcome.node.relative_offset[0] <= 1.0
    assert 0.0 <= outcome.node.relative_offset[1] <= 1.0
    assert outcome.crop_box == BoundingBox(x=100, y=50, width=600, height=400)
    assert len(events) == 1
    assert events[0].payload["step_id"] == "step-2"
    assert events[0].payload["source"] == GroundSource.VLM_ROI_CROP.value


def test_ground_falls_back_to_grid_cell_when_bbox_missing() -> None:
    client = _mock_client(
        {
            "found": True,
            "label": "Approve",
            "control_type": "Button",
            "bbox_1000": None,
            "grid_cell": "C4",
            "confidence": 0.81,
            "reason": "Matched cell center",
        }
    )
    img = Image.new("RGB", (800, 600), color=(255, 255, 255))

    with client, CroppedVisionGrounder(client=client) as grounder:
        outcome = grounder.ground(image=img, target_description="Approve button")

    assert outcome.found is True
    assert outcome.node is not None
    assert outcome.node.properties["grid_cell"] == "C4"
    assert outcome.node.bounds.width > 0
    assert outcome.node.bounds.height > 0


def test_ground_returns_not_found_and_validates_description() -> None:
    client = _mock_client(
        {
            "found": False,
            "label": "",
            "control_type": "Unknown",
            "bbox_1000": None,
            "grid_cell": "",
            "confidence": 0.0,
            "reason": "Control not visible",
        }
    )
    img = Image.new("RGB", (640, 480), color=(240, 240, 240))

    with client, CroppedVisionGrounder(client=client) as grounder:
        outcome = grounder.ground(image=img, target_description="Missing control")
        assert outcome.found is False
        assert outcome.node is None

        with pytest.raises(ValueError):
            grounder.ground(image=img, target_description="   ")
