"""Offline PII Enclave: local OCR + regex/NER detection, OpenCV masking & tokenization."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from taskdive.bus import InMemoryEventBus
from taskdive.config import PrivacyConfig
from taskdive.enclave.capture import CapturedFrame
from taskdive.enclave.vault import EphemeralTokenVault
from taskdive.schemas import (
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    MaskedFrame,
    PIISpan,
)


@dataclass(slots=True)
class OCRWord:
    """Single recognized text box produced by offline OCR."""

    text: str
    bounds: BoundingBox
    confidence: float = 1.0


OCRProvider = Callable[[np.ndarray], list[OCRWord]]


class RapidOCRAdapter:
    """Lazy-loaded offline RapidOCR wrapper returning OCRWord items."""

    def __init__(self) -> None:
        self._engine: Any = None

    def _get_engine(self) -> Any:
        if self._engine is None:
            from rapidocr_onnxruntime import RapidOCR

            self._engine = RapidOCR()
        return self._engine

    def __call__(self, image_bgr: np.ndarray) -> list[OCRWord]:
        engine = self._get_engine()
        img_h, img_w = int(image_bgr.shape[0]), int(image_bgr.shape[1])
        scale = 1.0
        ocr_input = image_bgr
        longest = max(img_w, img_h)
        if longest > 1280:
            scale = 1280.0 / float(longest)
            ocr_input = cv2.resize(
                image_bgr,
                (max(1, int(round(img_w * scale))), max(1, int(round(img_h * scale)))),
                interpolation=cv2.INTER_AREA,
            )

        result, _ = engine(ocr_input)
        if not result:
            return []

        inv = 1.0 / scale
        words: list[OCRWord] = []
        for item in result:
            quad, text, score = item[0], str(item[1]), float(item[2])
            xs = [int(round(pt[0] * inv)) for pt in quad]
            ys = [int(round(pt[1] * inv)) for pt in quad]
            x1, x2 = max(0, min(xs)), min(img_w, max(xs))
            y1, y2 = max(0, min(ys)), min(img_h, max(ys))
            if x2 <= x1 or y2 <= y1 or not text.strip():
                continue
            words.append(
                OCRWord(
                    text=text,
                    bounds=BoundingBox(x=x1, y=y1, width=x2 - x1, height=y2 - y1),
                    confidence=max(0.0, min(1.0, score)),
                )
            )
        return words


_DEFAULT_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("EMAIL", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("CARD", re.compile(r"\b(?:\d[ -]?){13,18}\d\b")),
    ("INVOICE_ID", re.compile(r"\b(?:INV|INVOICE)[-#:]?\d{3,10}\b", re.IGNORECASE)),
    ("ACCOUNT", re.compile(r"\b(?:ACCT|ACC|ACCOUNT)[-#:]?\d{4,14}\b", re.IGNORECASE)),
    (
        "PHONE",
        re.compile(r"(?<!\d)(?:\+?1[-.\s]?)?\(?\d{3}\)?[-.\s]\d{3}[-.\s]\d{4}\b"),
    ),
)


@dataclass(slots=True)
class TextMatch:
    """Detected PII substring within text."""

    category: str
    value: str
    start: int
    end: int


class PIIPatternDetector:
    """Offline regex/NER-style detector for structured PII entities."""

    def __init__(
        self,
        enabled_categories: tuple[str, ...] | None = None,
    ) -> None:
        self._enabled = (
            frozenset(c.upper() for c in enabled_categories)
            if enabled_categories is not None
            else None
        )

    def detect_in_text(self, text: str) -> list[TextMatch]:
        """Return non-overlapping PII matches ordered by start index."""
        if not text:
            return []

        candidates: list[TextMatch] = []
        for category, pattern in _DEFAULT_PATTERNS:
            if self._enabled is not None and category not in self._enabled:
                continue
            for match in pattern.finditer(text):
                if category == "CARD":
                    digits = re.sub(r"\D", "", match.group(0))
                    if not (13 <= len(digits) <= 19):
                        continue
                candidates.append(
                    TextMatch(
                        category=category,
                        value=match.group(0),
                        start=match.start(),
                        end=match.end(),
                    )
                )

        candidates.sort(key=lambda m: (m.start, -(m.end - m.start)))
        accepted: list[TextMatch] = []
        last_end = -1
        for item in candidates:
            if item.start >= last_end:
                accepted.append(item)
                last_end = item.end
        return accepted

    def detect_in_ocr_words(
        self,
        words: list[OCRWord],
    ) -> list[tuple[str, str, BoundingBox, float]]:
        """Detect PII spans across OCR words, returning proportional sub-boxes."""
        detections: list[tuple[str, str, BoundingBox, float]] = []
        for word in words:
            matches = self.detect_in_text(word.text)
            if not matches:
                continue
            total_len = max(1, len(word.text))
            for m in matches:
                rel_x1 = m.start / total_len
                rel_x2 = m.end / total_len
                sub_x = word.bounds.x + int(round(word.bounds.width * rel_x1))
                sub_w = max(1, int(round(word.bounds.width * (rel_x2 - rel_x1))))
                sub_box = BoundingBox(
                    x=sub_x,
                    y=word.bounds.y,
                    width=min(sub_w, max(1, word.bounds.right - sub_x)),
                    height=word.bounds.height,
                )
                detections.append((m.category, m.value, sub_box, word.confidence))
        return detections


class PIIEnclave:
    """Zero-egress PII sanitizer combining OCR, regex detection, masking & token vault."""

    def __init__(
        self,
        config: PrivacyConfig | None = None,
        vault: EphemeralTokenVault | None = None,
        ocr_fn: OCRProvider | None = None,
        bus: InMemoryEventBus | None = None,
    ) -> None:
        self.config = config or PrivacyConfig()
        self.vault = vault or EphemeralTokenVault()
        self._ocr_fn: OCRProvider = ocr_fn or RapidOCRAdapter()
        self._bus = bus
        self._detector = PIIPatternDetector(
            enabled_categories=self.config.token_categories
        )

    def sanitize_text(self, text: str) -> str:
        """Replace detected PII in text with ephemeral tokens from the vault."""
        if not text or not self.config.enable_regex_ner:
            return text

        matches = self._detector.detect_in_text(text)
        if not matches:
            return text

        parts: list[str] = []
        cursor = 0
        for m in matches:
            parts.append(text[cursor : m.start])
            parts.append(self.vault.tokenize(m.category, m.value))
            cursor = m.end
        parts.append(text[cursor:])
        return "".join(parts)

    def redact_image(
        self,
        image_bgr: np.ndarray,
        spans: list[PIISpan],
    ) -> np.ndarray:
        """Visually mask PII bounding boxes and overlay semantic token labels."""
        masked = np.ascontiguousarray(image_bgr.copy())
        r, g, b = self.config.mask_color_rgb
        fill_bgr = (int(b), int(g), int(r))
        img_h, img_w = int(masked.shape[0]), int(masked.shape[1])

        for span in spans:
            x1 = max(0, span.bounds.x)
            y1 = max(0, span.bounds.y)
            x2 = min(img_w, span.bounds.right)
            y2 = min(img_h, span.bounds.bottom)
            if x2 <= x1 or y2 <= y1:
                continue

            cv2.rectangle(masked, (x1, y1), (x2, y2), fill_bgr, thickness=-1)
            font_scale = max(0.35, min(0.65, (y2 - y1) / 36.0))
            text_y = max(y1 + 12, min(y2 - 4, (y1 + y2) // 2 + 4))
            cv2.putText(
                masked,
                span.token,
                (x1 + 4, text_y),
                cv2.FONT_HERSHEY_SIMPLEX,
                font_scale,
                (240, 244, 255),
                1,
                cv2.LINE_AA,
            )

        return masked

    def process_frame(
        self,
        frame: CapturedFrame | np.ndarray,
        run_id: str | None = None,
        ocr_words: list[OCRWord] | None = None,
        dpi_scale: float = 1.0,
    ) -> tuple[np.ndarray, MaskedFrame]:
        """Run offline OCR + PII tokenization + OpenCV visual masking on a frame."""
        if isinstance(frame, CapturedFrame):
            raw_bgr = frame.image_bgr
            effective_dpi = frame.dpi_scale
        else:
            raw_bgr = frame
            effective_dpi = dpi_scale

        height, width = int(raw_bgr.shape[0]), int(raw_bgr.shape[1])
        words = (
            ocr_words
            if ocr_words is not None
            else (self._ocr_fn(raw_bgr) if self.config.enable_ocr else [])
        )

        spans: list[PIISpan] = []
        if self.config.enable_regex_ner and words:
            for category, value, bounds, conf in self._detector.detect_in_ocr_words(
                words
            ):
                token = self.vault.tokenize(category, value)
                spans.append(
                    PIISpan(
                        token=token,
                        category=category,
                        bounds=bounds,
                        confidence=conf,
                    )
                )

        masked_bgr = self.redact_image(raw_bgr, spans)
        masked_meta = MaskedFrame(
            width=width,
            height=height,
            dpi_scale=effective_dpi,
            spans=spans,
            has_raw_in_vault=self.config.retain_raw_in_ram_only,
        )
        if self.config.retain_raw_in_ram_only:
            self.vault.store_raw_frame(masked_meta.frame_id, raw_bgr)

        if self._bus is not None and run_id:
            self._bus.publish(
                ExecutionEvent(
                    topic=EventTopic.FRAME_MASKED,
                    run_id=run_id,
                    source_agent="enclave",
                    payload={
                        "frame_id": masked_meta.frame_id,
                        "span_count": len(spans),
                        "tokens": [s.token for s in spans],
                    },
                )
            )

        return masked_bgr, masked_meta
