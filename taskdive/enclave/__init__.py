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
from taskdive.enclave.enclave import (
    OCRWord,
    PIIEnclave,
    PIIPatternDetector,
    RapidOCRAdapter,
    TextMatch,
)
from taskdive.enclave.vault import EphemeralTokenVault

__all__ = [
    "CapturedFrame",
    "EphemeralTokenVault",
    "OCRWord",
    "PIIEnclave",
    "PIIPatternDetector",
    "ROICrop",
    "RapidOCRAdapter",
    "ScreenCapturer",
    "TextMatch",
    "enable_dpi_awareness",
    "encode_jpeg",
    "encode_png",
    "extract_roi_crop",
    "get_dpi_scale",
]
