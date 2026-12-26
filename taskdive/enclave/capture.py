"""DPI-aware desktop capture (mss) and tight ROI crop extraction (OpenCV)."""

from __future__ import annotations

import ctypes
import sys
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import cv2
import mss
import numpy as np

from taskdive.schemas import BoundingBox

_DPI_AWARENESS_INITIALIZED = False


def enable_dpi_awareness() -> bool:
    """Enable Per-Monitor V2 DPI awareness on Windows (no-op on other OSes)."""
    global _DPI_AWARENESS_INITIALIZED
    if _DPI_AWARENESS_INITIALIZED:
        return True
    if sys.platform != "win32":
        return False

    try:
        user32 = ctypes.windll.user32
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
        if hasattr(
            user32, "SetProcessDpiAwarenessContext"
        ) and user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            _DPI_AWARENESS_INITIALIZED = True
            return True
    except Exception:
        pass

    try:
        shcore = ctypes.windll.shcore
        # PROCESS_PER_MONITOR_DPI_AWARE = 2
        if shcore.SetProcessDpiAwareness(2) == 0:
            _DPI_AWARENESS_INITIALIZED = True
            return True
    except Exception:
        pass

    return False


def get_dpi_scale(monitor_bounds: dict[str, int] | None = None) -> float:
    """Return display scale factor (e.g. 1.0, 1.25, 1.5) for the given monitor."""
    if sys.platform != "win32":
        return 1.0

    enable_dpi_awareness()
    try:
        user32 = ctypes.windll.user32
        shcore = ctypes.windll.shcore

        x = int((monitor_bounds or {}).get("left", 0)) + 1
        y = int((monitor_bounds or {}).get("top", 0)) + 1

        class _Point(ctypes.Structure):
            _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]

        # MONITOR_DEFAULTTONEAREST = 2
        hmon = user32.MonitorFromPoint(_Point(x, y), 2)
        if hmon:
            dpi_x = ctypes.c_uint()
            dpi_y = ctypes.c_uint()
            # MDT_EFFECTIVE_DPI = 0
            if (
                shcore.GetDpiForMonitor(
                    hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)
                )
                == 0
                and dpi_x.value > 0
            ):
                return round(dpi_x.value / 96.0, 4)
    except Exception:
        pass

    return 1.0


@dataclass(slots=True)
class CapturedFrame:
    """In-memory BGR frame with physical dimensions and DPI metadata."""

    image_bgr: np.ndarray
    width: int
    height: int
    dpi_scale: float = 1.0
    monitor_index: int = 1
    offset_x: int = 0
    offset_y: int = 0


@dataclass(slots=True)
class ROICrop:
    """Tightly cropped region-of-interest image with source-space coordinates."""

    image_bgr: np.ndarray
    source_bounds: BoundingBox
    scale_factor: float = 1.0

    @property
    def width(self) -> int:
        return int(self.image_bgr.shape[1])

    @property
    def height(self) -> int:
        return int(self.image_bgr.shape[0])

    def to_png_bytes(self) -> bytes:
        """Encode the cropped ROI to PNG bytes in memory."""
        return encode_png(self.image_bgr)

    def to_jpeg_bytes(self, quality: int = 90) -> bytes:
        """Encode the cropped ROI to JPEG bytes in memory."""
        return encode_jpeg(self.image_bgr, quality=quality)


def encode_png(image_bgr: np.ndarray) -> bytes:
    """Encode a BGR numpy image to PNG bytes."""
    ok, buf = cv2.imencode(".png", image_bgr)
    if not ok:
        raise ValueError("Failed to encode image as PNG.")
    return buf.tobytes()


def encode_jpeg(image_bgr: np.ndarray, quality: int = 90) -> bytes:
    """Encode a BGR numpy image to JPEG bytes."""
    clamped_q = max(1, min(100, int(quality)))
    ok, buf = cv2.imencode(".jpg", image_bgr, [cv2.IMWRITE_JPEG_QUALITY, clamped_q])
    if not ok:
        raise ValueError("Failed to encode image as JPEG.")
    return buf.tobytes()


def extract_roi_crop(
    frame: np.ndarray | CapturedFrame,
    bounds: BoundingBox,
    padding: int = 0,
    max_dim: int = 1024,
) -> ROICrop:
    """Extract a clamped ROI crop from a frame and optionally downscale to max_dim."""
    if padding < 0:
        raise ValueError("padding must be >= 0")

    image = frame.image_bgr if isinstance(frame, CapturedFrame) else frame
    if image.ndim < 2:
        raise ValueError("frame image must have at least 2 dimensions")

    frame_h, frame_w = int(image.shape[0]), int(image.shape[1])
    if frame_h <= 0 or frame_w <= 0:
        raise ValueError("frame image must be non-empty")

    x1 = max(0, bounds.x - padding)
    y1 = max(0, bounds.y - padding)
    x2 = min(frame_w, bounds.right + padding)
    y2 = min(frame_h, bounds.bottom + padding)

    if x2 <= x1 or y2 <= y1:
        raise ValueError(
            f"ROI bounds {bounds.as_tuple()} with padding={padding} do not intersect "
            f"frame size ({frame_w}x{frame_h})."
        )

    cropped = np.ascontiguousarray(image[y1:y2, x1:x2])
    clamped_bounds = BoundingBox(x=x1, y=y1, width=x2 - x1, height=y2 - y1)

    scale_factor = 1.0
    crop_h, crop_w = int(cropped.shape[0]), int(cropped.shape[1])
    longest = max(crop_h, crop_w)
    if max_dim > 0 and longest > max_dim:
        scale_factor = max_dim / float(longest)
        new_w = max(1, int(round(crop_w * scale_factor)))
        new_h = max(1, int(round(crop_h * scale_factor)))
        cropped = cv2.resize(cropped, (new_w, new_h), interpolation=cv2.INTER_AREA)

    return ROICrop(
        image_bgr=cropped,
        source_bounds=clamped_bounds,
        scale_factor=scale_factor,
    )


class ScreenCapturer:
    """DPI-aware desktop screen capturer backed by mss."""

    def __init__(
        self,
        mss_factory: Callable[[], Any] | None = None,
        dpi_scale_fn: Callable[[dict[str, int] | None], float] | None = None,
    ) -> None:
        self._mss_factory = mss_factory or mss.mss
        self._dpi_scale_fn = dpi_scale_fn or get_dpi_scale
        enable_dpi_awareness()

    def capture_monitor(self, monitor_index: int = 1) -> CapturedFrame:
        """Capture an entire monitor (1-based index; 0 captures all monitors)."""
        if monitor_index < 0:
            raise ValueError("monitor_index must be >= 0")

        with self._mss_factory() as sct:
            monitors = sct.monitors
            if monitor_index >= len(monitors):
                raise IndexError(
                    f"monitor_index {monitor_index} out of range (found {len(monitors) - 1} monitor(s))."
                )
            mon = monitors[monitor_index]
            raw = sct.grab(mon)
            bgra = np.asarray(raw, dtype=np.uint8)
            bgr = np.ascontiguousarray(bgra[:, :, :3])
            dpi_scale = float(self._dpi_scale_fn(mon))
            return CapturedFrame(
                image_bgr=bgr,
                width=int(bgr.shape[1]),
                height=int(bgr.shape[0]),
                dpi_scale=dpi_scale,
                monitor_index=monitor_index,
                offset_x=int(mon.get("left", 0)),
                offset_y=int(mon.get("top", 0)),
            )

    def capture_region(
        self, bounds: BoundingBox, monitor_index: int = 1
    ) -> CapturedFrame:
        """Capture a specific screen rectangle using mss."""
        with self._mss_factory() as sct:
            region = {
                "left": bounds.x,
                "top": bounds.y,
                "width": bounds.width,
                "height": bounds.height,
            }
            raw = sct.grab(region)
            bgra = np.asarray(raw, dtype=np.uint8)
            bgr = np.ascontiguousarray(bgra[:, :, :3])
            dpi_scale = float(self._dpi_scale_fn(region))
            return CapturedFrame(
                image_bgr=bgr,
                width=int(bgr.shape[1]),
                height=int(bgr.shape[0]),
                dpi_scale=dpi_scale,
                monitor_index=monitor_index,
                offset_x=bounds.x,
                offset_y=bounds.y,
            )
