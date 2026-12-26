"""Render synthetic audit frames and compare the masked target region."""

from dataclasses import dataclass
from io import BytesIO
from typing import Literal

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from skimage.metrics import structural_similarity

SIZE = (640, 340)
ROI = (45, 145, 595, 246)
PAPER = "#ffffff"
INK = "#171d30"
MUTED = "#586278"
ACCENT = "#4247da"
CHANGE = "#b02843"
FrameView = Literal["masked", "raw", "before", "delta"]


def sample_frame(step: dict, *, before=False, raw=False) -> Image.Image:
    """Draw the same sample surface for all three audit views."""
    frame = Image.new("RGB", SIZE, "#edefff")
    draw = ImageDraw.Draw(frame)
    title = ImageFont.load_default(size=27)
    caption = ImageFont.load_default(size=18)
    value_font = ImageFont.load_default(size=23)
    draw.rounded_rectangle((20, 20, 620, 320), radius=20, fill=PAPER)
    draw.text((45, 45), step["app"], font=title, fill=INK)
    draw.text((45, 110), step["field"], font=caption, fill=MUTED)
    draw.rounded_rectangle(ROI, radius=12, fill="#f6f7fa", outline=ACCENT, width=3)
    value = step["original"] if raw else step["masked"]
    if before:
        value = step.get("before_masked", step["masked"])
    if "[" in value:
        draw.rounded_rectangle((70, 172, 570, 219), radius=6, fill=INK)
        draw.text((83, 179), value, font=value_font, fill=PAPER)
    else:
        draw.text((70, 179), value, font=value_font, fill=INK)
    draw.text((45, 277), "Fictional audit frame", font=caption, fill=MUTED)
    return frame


@dataclass(frozen=True)
class RoiComparison:
    similarity: float
    heatmap: Image.Image


def compare_roi(before: Image.Image, after: Image.Image) -> RoiComparison:
    """Compare local luminance structure inside the selected control."""
    a = np.asarray(before.crop(ROI).convert("L"))
    b = np.asarray(after.crop(ROI).convert("L"))
    score, similarity = structural_similarity(a, b, data_range=255, full=True)
    # Structural difference 1 - SSIM ranges from 0 to 2. Clamp at 1 for display.
    alpha = np.asarray(np.clip(1.0 - similarity, 0, 1) * 225, dtype=np.uint8)
    tint = Image.new("RGB", a.shape[::-1], CHANGE)
    result = after.copy()
    result.paste(tint, ROI[:2], Image.fromarray(alpha))
    return RoiComparison(float(score), result)


def png(image: Image.Image) -> bytes:
    with BytesIO() as buffer:
        image.save(buffer, format="PNG")
        return buffer.getvalue()


def sample_frame_png(step: dict, view: FrameView) -> bytes:
    if view == "before":
        return png(sample_frame(step, before=True))
    after = sample_frame(step, raw=view == "raw")
    if view == "delta":
        after = compare_roi(sample_frame(step, before=True), after).heatmap
    return png(after)
