"""Unit tests for DPI-aware desktop capture and OpenCV ROI crop extraction."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from taskdive.enclave.capture import (
    CapturedFrame,
    ScreenCapturer,
    extract_roi_crop,
)
from taskdive.schemas import BoundingBox


class _FakeMSS:
    """Minimal headless mss stub returning deterministic BGRA buffers."""

    def __init__(self, width: int = 320, height: int = 180) -> None:
        self.width = width
        self.height = height
        self.monitors = [
            {"left": 0, "top": 0, "width": width, "height": height},
            {"left": 0, "top": 0, "width": width, "height": height},
        ]
        self.last_grab_arg: dict[str, int] | None = None

    def __enter__(self) -> _FakeMSS:
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def grab(self, region: dict[str, int]) -> np.ndarray:
        self.last_grab_arg = dict(region)
        w = int(region["width"])
        h = int(region["height"])
        bgra = np.zeros((h, w, 4), dtype=np.uint8)
        bgra[:, :, 0] = 10
        bgra[:, :, 1] = 20
        bgra[:, :, 2] = 30
        bgra[:, :, 3] = 255
        return bgra


def test_extract_roi_crop_preserves_pixels_and_bounds() -> None:
    img = np.zeros((100, 120, 3), dtype=np.uint8)
    img[20:50, 30:70] = (11, 22, 33)

    crop = extract_roi_crop(img, BoundingBox(x=30, y=20, width=40, height=30))
    assert crop.width == 40
    assert crop.height == 30
    assert crop.scale_factor == 1.0
    assert crop.source_bounds.as_tuple() == (30, 20, 40, 30)
    assert np.all(crop.image_bgr == np.array([11, 22, 33], dtype=np.uint8))


def test_extract_roi_crop_clamps_padding_to_frame_edges() -> None:
    frame = CapturedFrame(
        image_bgr=np.full((80, 100, 3), 128, dtype=np.uint8),
        width=100,
        height=80,
        dpi_scale=1.5,
    )
    crop = extract_roi_crop(
        frame,
        BoundingBox(x=5, y=5, width=90, height=70),
        padding=20,
    )
    assert crop.source_bounds.as_tuple() == (0, 0, 100, 80)
    assert (crop.width, crop.height) == (100, 80)


def test_extract_roi_crop_downscales_when_exceeding_max_dim() -> None:
    img = np.zeros((600, 1200, 3), dtype=np.uint8)
    crop = extract_roi_crop(
        img,
        BoundingBox(x=0, y=0, width=1200, height=600),
        max_dim=300,
    )
    assert crop.width == 300
    assert crop.height == 150
    assert crop.scale_factor == pytest.approx(0.25)


def test_extract_roi_crop_rejects_out_of_bounds_or_negative_padding() -> None:
    img = np.zeros((50, 50, 3), dtype=np.uint8)
    with pytest.raises(ValueError, match="do not intersect"):
        extract_roi_crop(img, BoundingBox(x=60, y=60, width=10, height=10))
    with pytest.raises(ValueError, match="padding"):
        extract_roi_crop(img, BoundingBox(x=0, y=0, width=10, height=10), padding=-1)


def test_roi_crop_encodes_png_and_jpeg() -> None:
    img = np.full((32, 48, 3), 200, dtype=np.uint8)
    crop = extract_roi_crop(img, BoundingBox(x=0, y=0, width=48, height=32))

    png_bytes = crop.to_png_bytes()
    decoded_png = cv2.imdecode(
        np.frombuffer(png_bytes, dtype=np.uint8), cv2.IMREAD_COLOR
    )
    assert decoded_png is not None
    assert decoded_png.shape == (32, 48, 3)

    jpg_bytes = crop.to_jpeg_bytes(quality=85)
    decoded_jpg = cv2.imdecode(
        np.frombuffer(jpg_bytes, dtype=np.uint8), cv2.IMREAD_COLOR
    )
    assert decoded_jpg is not None
    assert decoded_jpg.shape == (32, 48, 3)


def test_screen_capturer_monitor_and_region() -> None:
    fake = _FakeMSS(width=200, height=100)
    capturer = ScreenCapturer(
        mss_factory=lambda: fake,
        dpi_scale_fn=lambda _mon: 1.25,
    )

    frame = capturer.capture_monitor(monitor_index=1)
    assert (frame.width, frame.height) == (200, 100)
    assert frame.dpi_scale == 1.25
    assert frame.image_bgr.shape == (100, 200, 3)
    assert np.all(frame.image_bgr[0, 0] == np.array([10, 20, 30], dtype=np.uint8))

    region_frame = capturer.capture_region(BoundingBox(x=10, y=15, width=40, height=25))
    assert (region_frame.width, region_frame.height) == (40, 25)
    assert (region_frame.offset_x, region_frame.offset_y) == (10, 15)

    with pytest.raises(IndexError):
        capturer.capture_monitor(monitor_index=5)
