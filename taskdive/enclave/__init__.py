"""Offline PII detection, visual masking, capture, and ephemeral token vault."""

from taskdive.enclave.capture import (
    CapturedFrame,
    ROICrop,
    ScreenCapturer,
    enable_dpi_awareness,
    encode_jpeg,
    encode_png,
    extract_roi_crop,
    get_dpi_scale,
)

__all__ = [
    "CapturedFrame",
    "ROICrop",
    "ScreenCapturer",
    "enable_dpi_awareness",
    "encode_jpeg",
    "encode_png",
    "extract_roi_crop",
    "get_dpi_scale",
]
