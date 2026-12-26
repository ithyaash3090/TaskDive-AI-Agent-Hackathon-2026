"""Tests for canonical multi-app trace recording and Judge Sandbox verification."""

from __future__ import annotations

import pytest

from taskdive.memory.store import TaskDiveMemoryStore
from taskdive.sandbox import (
    CANONICAL_TRACE_IDS,
    DEFAULT_TRACES_DIR,
    TraceExporter,
    record_all_canonical_traces,
    record_canonical_trace,
    verify_canonical_trace,
)


def test_record_all_canonical_traces_end_to_end_and_sqlite_export(tmp_path) -> None:
    store = TaskDiveMemoryStore(tmp_path / "canonical.sqlite3")
    try:
        bundles = record_all_canonical_traces(output_dir=tmp_path, store=store)
        assert set(bundles) == set(CANONICAL_TRACE_IDS)

        summary = store.telemetry_summary()
        assert summary["total_runs"] == 3
        assert summary["total_egress_kb"] == 0.0

        inv = bundles["invoice_pdf_to_erp"]
        assert inv.roi_telemetry.tier2_vlm_steps >= 1
        assert any(s.hitl_checkpoint is not None for s in inv.steps)
        assert "vendor@northwind.test" not in inv.model_dump_json()

        sheet = bundles["spreadsheet_reconciliation"]
        assert len(sheet.recovery_branches) >= 1
        assert any(s.hitl_checkpoint is not None for s in sheet.steps)

        notes = bundles["window_tiling_summary_draft"]
        assert notes.roi_telemetry.tier1_ratio == 1.0
        assert all(s.hitl_checkpoint is None for s in notes.steps)

        for sid in CANONICAL_TRACE_IDS:
            loaded = TraceExporter().load_bundle(tmp_path / f"{sid}.json")
            report = verify_canonical_trace(loaded, expected_scenario=sid)
            assert report.passed is True, report.errors
    finally:
        store.close()


def test_verify_canonical_trace_rejects_leaked_pii_or_missing_guards() -> None:
    bundle, _ = record_canonical_trace("invoice_pdf_to_erp")
    leaked_step = bundle.steps[2].model_copy(
        update={"sanitized_payload": "vendor@northwind.test"}
    )
    bad = bundle.model_copy(
        update={
            "steps": [
                bundle.steps[0],
                bundle.steps[1],
                leaked_step,
                bundle.steps[3],
            ],
            "zero_egress_verified": False,
        }
    )
    report = verify_canonical_trace(bad, expected_scenario="invoice_pdf_to_erp")
    assert report.passed is False
    assert any("Egress" in err for err in report.errors)
    assert any("PII" in err or "email" in err.lower() for err in report.errors)

    with pytest.raises(ValueError, match="Unknown scenario"):
        record_canonical_trace("unknown_workflow")


def test_committed_canonical_prototype_bundles_pass_verification() -> None:
    exporter = TraceExporter()
    for sid in CANONICAL_TRACE_IDS:
        path = DEFAULT_TRACES_DIR / f"{sid}.json"
        assert path.is_file(), f"Missing canonical trace artifact: {path}"
        bundle = exporter.load_bundle(path)
        report = verify_canonical_trace(bundle, expected_scenario=sid)
        assert report.passed is True, f"{sid}: {report.errors}"
