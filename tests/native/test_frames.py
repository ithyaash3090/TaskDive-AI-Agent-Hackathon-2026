import numpy as np
import pytest
from PyQt5.QtCore import Qt
from PyQt5.QtGui import QImage
from PyQt5.QtTest import QTest

from taskdive.hud.examples import SAMPLES
from taskdive.hud.frames import from_bgr, sample_pair
from taskdive.hud.session import HudSession
from taskdive.hud.spotlight import Spotlight
from taskdive import InMemoryEventBus
from taskdive.schemas import MaskedFrame


def pair():
    meta = MaskedFrame(width=80, height=60)
    masked = QImage(80, 60, QImage.Format_RGB32)
    masked.fill(Qt.black)
    raw = masked.copy()
    raw.fill(Qt.red)
    return meta, masked, raw


def test_bgr_adapter_detaches_strided_capture():
    pixels = np.zeros((10, 20, 3), dtype=np.uint8)
    pixels[2, 4] = (3, 45, 221)
    owned = from_bgr(pixels[:, ::2])
    pixels.fill(0)
    assert owned.pixelColor(2, 2).getRgb() == (221, 45, 3, 255)
    with pytest.raises(ValueError):
        from_bgr(np.zeros((2, 2, 4), dtype=np.uint8))


def test_live_preview_requires_active_run_and_explicit_reveal(hud, qt):
    hud.compare.click()
    hud.session.start("Inspect")
    qt.processEvents()
    preview = hud.preview
    meta, masked, raw = pair()
    run = hud.session.run_id
    preview.display_pair("wrong-run", meta, masked, raw)
    assert preview.masked.pixmap() is None
    preview.display_pair(run, meta, masked, raw)
    assert preview.raw.pixmap() is None
    assert preview.masked.pixmap().toImage().pixelColor(0, 0).name() == "#000000"
    QTest.mousePress(preview.control, Qt.LeftButton)
    preview.display_pair(run, meta, masked, raw)
    assert preview.raw.pixmap().toImage().pixelColor(0, 0).name() == "#ff0000"
    QTest.mouseRelease(preview.control, Qt.LeftButton)
    assert preview.raw.pixmap() is None
    assert all(not event.payload for event in hud.session.bus.history())
    hud.session.interrupt()
    assert preview.masked.pixmap() is None


def test_stale_and_mismatched_frames_clear(hud, qt):
    hud.compare.click()
    hud.session.start("Read")
    preview = hud.preview
    run = hud.session.run_id
    meta, masked, raw = pair()
    meta.has_raw_in_vault = False
    QTest.mousePress(preview.control, Qt.LeftButton)
    preview.display_pair(run, meta, masked, raw)
    assert preview.raw.pixmap() is None
    assert preview.masked.pixmap() is not None
    preview.display_pair(run, meta, QImage(), raw)
    assert preview.masked.pixmap() is None
    preview.display_pair(run, meta, masked, raw)
    preview.timeout.timeout.emit()
    assert preview.masked.pixmap() is None
    preview.display_pair(run, meta, masked, raw)
    hud.hide()
    assert preview.masked.pixmap() is None
    preview.display_pair(run, meta, masked, raw)
    assert preview.masked.pixmap() is None


def test_release_timeout_and_reveal_while_inactive(hud, qt):
    hud.compare.click()
    hud.session.start("Test")
    qt.processEvents()
    preview = hud.preview
    run = hud.session.run_id
    QTest.mousePress(preview.control, Qt.LeftButton)
    preview.display_pair(run, *pair())
    assert preview.raw.pixmap() is not None
    preview.timer.timeout.emit()
    preview.display_pair(run, *pair())
    assert preview.raw.pixmap() is None
    QTest.mouseRelease(preview.control, Qt.LeftButton)


def test_demo_updates_both_views_and_pauses(qt):
    window = Spotlight(HudSession(InMemoryEventBus()), demo=True)
    try:
        window.present()
        qt.processEvents()
        preview = window.preview
        window.compare.click()
        qt.processEvents()
        assert preview.timer.isActive() and preview.isVisible()
        assert preview.raw.pixmap() and preview.masked.pixmap()
        assert "1 of 3" in preview.meta.text()
        preview.next_sample()
        assert "2 of 3" in preview.meta.text()
        preview.control.click()
        assert not preview.timer.isActive()
        preview.control.click()
        assert preview.timer.isActive()
        window.compare.click()
        assert not preview.isVisible()
        assert not preview.timer.isActive()
        assert preview.raw.pixmap() is None
    finally:
        window.close()


def test_synthetic_pair_uses_enclave_spans_and_preserves_total(qt):
    for item in SAMPLES:
        raw, masked, metadata = sample_pair(item)
        assert [span.token for span in metadata.spans] == [
            "[INVOICE_ID_1]",
            "[EMAIL_1]",
        ]
        for span in metadata.spans:
            assert (
                masked.pixelColor(span.bounds.x + 1, span.bounds.y + 1).name()
                == "#171d30"
            )
        assert raw.copy(0, 230, 620, 80) == masked.copy(
            0, 230, 620, 80
        ).convertToFormat(raw.format())


def test_vault_lookup_is_scoped_to_visible_frame_and_press(hud, qt, monkeypatch):
    from taskdive.enclave import PIIEnclave

    enclave = PIIEnclave()
    frames = np.zeros((30, 40, 3), dtype=np.uint8)
    masked, metadata = enclave.process_frame(frames, ocr_words=[])
    calls = []
    fetch = enclave.vault.get_raw_frame

    def record(frame_id):
        calls.append(frame_id)
        return fetch(frame_id)

    monkeypatch.setattr(enclave.vault, "get_raw_frame", record)
    hud.compare.click()
    hud.session.start("Test")
    qt.processEvents()
    preview = hud.preview
    args = (hud.session.run_id, masked, metadata, enclave.vault)
    preview.display_enclave_frame(*args)
    assert not calls and preview.raw.pixmap() is None
    QTest.mousePress(preview.control, Qt.LeftButton)
    preview.display_enclave_frame(*args)
    assert calls == [metadata.frame_id]
    assert preview.raw.pixmap() is not None
    enclave.vault.clear()
    preview.display_enclave_frame(*args)
    assert preview.raw.pixmap() is None
    QTest.mouseRelease(preview.control, Qt.LeftButton)
