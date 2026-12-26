"""ROI cropping, coordinate-grid overlay rendering, and screen-space mapping."""

from __future__ import annotations

import io
from string import ascii_uppercase

from PIL import Image, ImageDraw
from pydantic import BaseModel, Field

from taskdive.schemas import BlockerClass, BoundingBox


class ROICropProfile(BaseModel):
    """Adaptive crop and grid settings tuned per recovery blocker class."""

    blocker: BlockerClass
    padding_px: int = Field(ge=0)
    max_side_px: int = Field(gt=0, le=1024)
    grid_cols: int = Field(default=6, ge=2, le=26)
    grid_rows: int = Field(default=6, ge=2, le=26)


RECOVERY_CROP_PROFILES: dict[BlockerClass, ROICropProfile] = {
    BlockerClass.SPINNER_WAIT: ROICropProfile(
        blocker=BlockerClass.SPINNER_WAIT,
        padding_px=72,
        max_side_px=512,
        grid_cols=4,
        grid_rows=4,
    ),
    BlockerClass.FOCUS_LOSS: ROICropProfile(
        blocker=BlockerClass.FOCUS_LOSS,
        padding_px=128,
        max_side_px=640,
        grid_cols=6,
        grid_rows=6,
    ),
    BlockerClass.MODAL_POPUP: ROICropProfile(
        blocker=BlockerClass.MODAL_POPUP,
        padding_px=160,
        max_side_px=768,
        grid_cols=6,
        grid_rows=6,
    ),
    BlockerClass.LAYOUT_SHIFT: ROICropProfile(
        blocker=BlockerClass.LAYOUT_SHIFT,
        padding_px=192,
        max_side_px=896,
        grid_cols=8,
        grid_rows=8,
    ),
    BlockerClass.UNKNOWN: ROICropProfile(
        blocker=BlockerClass.UNKNOWN,
        padding_px=144,
        max_side_px=768,
        grid_cols=6,
        grid_rows=6,
    ),
}


class ROICropSpec(BaseModel):
    """Metadata mapping a cropped grid-encoded image back to screen pixels."""

    screen_width: int = Field(gt=0)
    screen_height: int = Field(gt=0)
    crop_box: BoundingBox
    encoded_width: int = Field(gt=0)
    encoded_height: int = Field(gt=0)
    scale_factor: float = Field(gt=0.0, le=1.0)
    grid_cols: int = Field(default=8, ge=2, le=26)
    grid_rows: int = Field(default=8, ge=2, le=26)


def compute_roi_crop_box(
    screen_width: int,
    screen_height: int,
    focus_box: BoundingBox,
    padding_px: int = 96,
    max_crop_px: int = 1024,
) -> BoundingBox:
    """Compute a clamped screen-space crop surrounding focus_box."""
    if screen_width <= 0 or screen_height <= 0:
        raise ValueError("Screen dimensions must be positive.")
    if max_crop_px <= 0:
        raise ValueError("max_crop_px must be positive.")

    x1 = max(0, focus_box.x - padding_px)
    y1 = max(0, focus_box.y - padding_px)
    x2 = min(screen_width, focus_box.right + padding_px)
    y2 = min(screen_height, focus_box.bottom + padding_px)

    width = max(1, min(x2 - x1, max_crop_px, screen_width - x1))
    height = max(1, min(y2 - y1, max_crop_px, screen_height - y1))
    return BoundingBox(x=x1, y=y1, width=width, height=height)


def compute_adaptive_recovery_crop(
    screen_width: int,
    screen_height: int,
    focus_box: BoundingBox | None = None,
    *,
    window_bounds: BoundingBox | None = None,
    blocker: BlockerClass = BlockerClass.UNKNOWN,
    retry_attempt: int = 1,
) -> tuple[BoundingBox, ROICropProfile]:
    """Compute blocker-specific ROI crop bounds that widen gently across retries."""
    if screen_width <= 0 or screen_height <= 0:
        raise ValueError("Screen dimensions must be positive.")
    if retry_attempt < 1:
        raise ValueError("retry_attempt must be >= 1.")

    base = RECOVERY_CROP_PROFILES.get(
        blocker, RECOVERY_CROP_PROFILES[BlockerClass.UNKNOWN]
    )
    extra_pad = min(192, (retry_attempt - 1) * 80)
    eff_pad = base.padding_px + extra_pad
    eff_max_side = min(1024, base.max_side_px + (retry_attempt - 1) * 128)
    profile = ROICropProfile(
        blocker=blocker,
        padding_px=eff_pad,
        max_side_px=eff_max_side,
        grid_cols=base.grid_cols,
        grid_rows=base.grid_rows,
    )

    anchor = focus_box or window_bounds
    anchor_overlaps = (
        anchor is not None
        and anchor.x < screen_width
        and anchor.y < screen_height
        and anchor.right > 0
        and anchor.bottom > 0
    )
    if anchor is None or not anchor_overlaps:
        return BoundingBox(
            x=0, y=0, width=screen_width, height=screen_height
        ), profile

    if focus_box is None and window_bounds is not None:
        crop = compute_roi_crop_box(
            screen_width,
            screen_height,
            window_bounds,
            padding_px=extra_pad,
            max_crop_px=max(screen_width, screen_height),
        )
        return crop, profile

    crop_cap = min(
        max(screen_width, screen_height),
        max(eff_max_side, anchor.width + eff_pad * 2, anchor.height + eff_pad * 2),
    )
    crop = compute_roi_crop_box(
        screen_width,
        screen_height,
        anchor,
        padding_px=eff_pad,
        max_crop_px=crop_cap,
    )
    if crop.right > screen_width or crop.bottom > screen_height:
        return BoundingBox(
            x=0, y=0, width=screen_width, height=screen_height
        ), profile
    return crop, profile


def encode_roi_with_grid(
    image: Image.Image,
    crop_box: BoundingBox | None = None,
    max_side_px: int = 1024,
    grid_cols: int = 8,
    grid_rows: int = 8,
) -> tuple[bytes, ROICropSpec]:
    """Crop image, resize within max_side_px, overlay coordinate grid, return PNG."""
    if max_side_px <= 0:
        raise ValueError("max_side_px must be positive.")
    if not 2 <= grid_cols <= 26 or not 2 <= grid_rows <= 26:
        raise ValueError("grid_cols and grid_rows must be between 2 and 26.")

    screen_w, screen_h = image.size
    box = crop_box or BoundingBox(x=0, y=0, width=screen_w, height=screen_h)
    clamped_x2 = min(screen_w, box.right)
    clamped_y2 = min(screen_h, box.bottom)
    if clamped_x2 <= box.x or clamped_y2 <= box.y:
        raise ValueError("crop_box falls outside the source image bounds.")

    effective_box = BoundingBox(
        x=box.x,
        y=box.y,
        width=clamped_x2 - box.x,
        height=clamped_y2 - box.y,
    )
    roi = image.crop(
        (effective_box.x, effective_box.y, effective_box.right, effective_box.bottom)
    ).convert("RGBA")

    longest = max(roi.width, roi.height)
    scale = min(1.0, max_side_px / longest)
    if scale < 1.0:
        new_w = max(1, round(roi.width * scale))
        new_h = max(1, round(roi.height * scale))
        roi = roi.resize((new_w, new_h), Image.Resampling.LANCZOS)

    overlay = Image.new("RGBA", roi.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    w, h = roi.size

    for col in range(1, grid_cols):
        gx = round((col / grid_cols) * w)
        draw.line([(gx, 0), (gx, h)], fill=(66, 71, 218, 95), width=1)
    for row in range(1, grid_rows):
        gy = round((row / grid_rows) * h)
        draw.line([(0, gy), (w, gy)], fill=(66, 71, 218, 95), width=1)

    for row in range(grid_rows):
        for col in range(grid_cols):
            label = f"{ascii_uppercase[col]}{row + 1}"
            lx = round((col / grid_cols) * w) + 4
            ly = round((row / grid_rows) * h) + 3
            draw.rectangle(
                [lx - 2, ly - 1, lx + 20, ly + 11], fill=(23, 29, 48, 135)
            )
            draw.text((lx, ly), label, fill=(255, 255, 255, 215))

    composited = Image.alpha_composite(roi, overlay).convert("RGB")
    buf = io.BytesIO()
    composited.save(buf, format="PNG", optimize=True)

    spec = ROICropSpec(
        screen_width=screen_w,
        screen_height=screen_h,
        crop_box=effective_box,
        encoded_width=w,
        encoded_height=h,
        scale_factor=scale,
        grid_cols=grid_cols,
        grid_rows=grid_rows,
    )
    return buf.getvalue(), spec


def normalized_to_screen_point(
    norm_x: float,
    norm_y: float,
    spec: ROICropSpec,
) -> tuple[int, int]:
    """Convert normalized [0..1000] ROI coordinates back to desktop screen pixels."""
    clamped_x = max(0.0, min(1000.0, norm_x))
    clamped_y = max(0.0, min(1000.0, norm_y))
    abs_x = spec.crop_box.x + round((clamped_x / 1000.0) * spec.crop_box.width)
    abs_y = spec.crop_box.y + round((clamped_y / 1000.0) * spec.crop_box.height)
    abs_x = max(spec.crop_box.x, min(spec.crop_box.right - 1, abs_x))
    abs_y = max(spec.crop_box.y, min(spec.crop_box.bottom - 1, abs_y))
    return abs_x, abs_y


def normalized_box_to_screen(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    spec: ROICropSpec,
) -> BoundingBox:
    """Convert normalized [0..1000] ROI bounding box [x1, y1, x2, y2] to screen box."""
    left, top = normalized_to_screen_point(min(x1, x2), min(y1, y2), spec)
    right, bottom = normalized_to_screen_point(max(x1, x2), max(y1, y2), spec)
    return BoundingBox(
        x=left,
        y=top,
        width=max(1, right - left),
        height=max(1, bottom - top),
    )


def grid_cell_to_normalized_center(
    cell_label: str,
    grid_cols: int = 8,
    grid_rows: int = 8,
) -> tuple[float, float]:
    """Convert an alphanumeric grid label (e.g. 'C4') to [0..1000] center coords."""
    cleaned = cell_label.strip().upper()
    if len(cleaned) < 2 or cleaned[0] not in ascii_uppercase[:grid_cols]:
        raise ValueError(f"Invalid grid column in cell label '{cell_label}'.")
    col_idx = ascii_uppercase.index(cleaned[0])
    if not cleaned[1:].isdigit():
        raise ValueError(f"Invalid grid row in cell label '{cell_label}'.")
    row_idx = int(cleaned[1:]) - 1
    if not 0 <= row_idx < grid_rows:
        raise ValueError(f"Grid row out of range in cell label '{cell_label}'.")
    nx = ((col_idx + 0.5) / grid_cols) * 1000.0
    ny = ((row_idx + 0.5) / grid_rows) * 1000.0
    return nx, ny
