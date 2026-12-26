"""Unit tests for offline PII detection, OpenCV redaction, and token vault."""

from __future__ import annotations

import numpy as np

from taskdive.bus import InMemoryEventBus
from taskdive.config import PrivacyConfig
from taskdive.enclave.enclave import OCRWord, PIIEnclave, PIIPatternDetector
from taskdive.enclave.vault import EphemeralTokenVault
from taskdive.schemas import BoundingBox, EventTopic


def test_token_vault_deterministic_and_reversible() -> None:
    vault = EphemeralTokenVault()

    t1 = vault.tokenize("EMAIL", "alice@acme.test")
    t1_again = vault.tokenize("EMAIL", "alice@acme.test")
    t2 = vault.tokenize("EMAIL", "bob@acme.test")
    inv = vault.tokenize("INVOICE_ID", "INV-1042")

    assert t1 == "[EMAIL_1]"
    assert t1_again == "[EMAIL_1]"
    assert t2 == "[EMAIL_2]"
    assert inv == "[INVOICE_ID_1]"
    assert vault.token_count == 3
    assert vault.resolve("[EMAIL_1]") == "alice@acme.test"
    assert vault.resolve("[MISSING_1]") is None

    masked = f"Send {inv} to {t1} and cc {t2}"
    assert (
        vault.detokenize(masked)
        == "Send INV-1042 to alice@acme.test and cc bob@acme.test"
    )


def test_token_vault_raw_frame_store_and_clear() -> None:
    vault = EphemeralTokenVault()
    raw = np.full((20, 30, 3), 77, dtype=np.uint8)

    vault.tokenize("CARD", "4111-2222-3333-4444")
    vault.store_raw_frame("frame-1", raw)
    assert vault.frame_count == 1

    retrieved = vault.get_raw_frame("frame-1")
    assert retrieved is not None
    assert np.array_equal(retrieved, raw)

    vault.clear()
    assert vault.token_count == 0
    assert vault.frame_count == 0
    assert vault.get_raw_frame("frame-1") is None


def test_pattern_detector_recognizes_pii_categories() -> None:
    detector = PIIPatternDetector()
    sample = (
        "Email billing@vendor.io for INV-90812, "
        "card 4111-2222-3333-4444, SSN 123-45-6789, "
        "phone 415-555-0199, ACCT-998877."
    )
    matches = detector.detect_in_text(sample)
    found = {(m.category, m.value) for m in matches}

    assert ("EMAIL", "billing@vendor.io") in found
    assert ("INVOICE_ID", "INV-90812") in found
    assert ("CARD", "4111-2222-3333-4444") in found
    assert ("SSN", "123-45-6789") in found
    assert ("PHONE", "415-555-0199") in found
    assert ("ACCOUNT", "ACCT-998877") in found


def test_enclave_sanitize_text_round_trip() -> None:
    enclave = PIIEnclave()
    original = "Forward INV-2026 to finance@example.com for payment."
    sanitized = enclave.sanitize_text(original)

    assert "finance@example.com" not in sanitized
    assert "INV-2026" not in sanitized
    assert "[EMAIL_1]" in sanitized
    assert "[INVOICE_ID_1]" in sanitized
    assert enclave.vault.detokenize(sanitized) == original


def test_enclave_process_frame_redacts_pixels_and_publishes_event() -> None:
    bus = InMemoryEventBus()
    cfg = PrivacyConfig(mask_color_rgb=(20, 30, 40))
    ocr_words = [
        OCRWord(
            text="alice@example.com",
            bounds=BoundingBox(x=20, y=20, width=180, height=28),
            confidence=0.98,
        ),
        OCRWord(
            text="Subtotal",
            bounds=BoundingBox(x=20, y=70, width=80, height=24),
            confidence=0.99,
        ),
    ]
    enclave = PIIEnclave(config=cfg, ocr_fn=lambda _img: ocr_words, bus=bus)

    raw_img = np.full((120, 240, 3), 255, dtype=np.uint8)
    masked_img, meta = enclave.process_frame(raw_img, run_id="run-p1")

    assert meta.width == 240
    assert meta.height == 120
    assert meta.has_raw_in_vault is True
    assert len(meta.spans) == 1
    assert meta.spans[0].token == "[EMAIL_1]"
    assert meta.spans[0].category == "EMAIL"

    # Masked region pixels are overwritten (BGR for RGB (20, 30, 40) is (40, 30, 20))
    assert not np.all(masked_img[20:48, 20:200] == 255)
    # Non-PII region remains untouched
    assert np.all(masked_img[70:94, 20:100] == 255)

    # Raw frame is preserved in RAM vault
    stored = enclave.vault.get_raw_frame(meta.frame_id)
    assert stored is not None
    assert np.array_equal(stored, raw_img)

    events = bus.history(topic=EventTopic.FRAME_MASKED, run_id="run-p1")
    assert len(events) == 1
    assert events[0].payload["span_count"] == 1
    assert events[0].payload["tokens"] == ["[EMAIL_1]"]
