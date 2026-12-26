"""Final release-readiness invariant tests across TaskDive."""

from __future__ import annotations

from fastapi.testclient import TestClient

from taskdive.sandbox import run_release_audit
from web.app import app as default_studio_app


def test_release_audit_passes_all_invariants() -> None:
    report = run_release_audit()
    assert report.passed is True, report.failures
    assert report.cloud_egress_kb == 0.0
    assert report.canonical_traces_verified == 3


def test_default_studio_app_serves_canonical_sandbox_bundles() -> None:
    client = TestClient(default_studio_app)
    health = client.get("/api/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok", "zero_egress_kb": 0}

    traces = client.get("/api/sandbox/traces")
    assert traces.status_code == 200
    payload = traces.json()
    assert payload["count"] >= 3
    ids = {item["bundle_id"] for item in payload["traces"]}
    assert {
        "invoice_pdf_to_erp",
        "spreadsheet_reconciliation",
        "window_tiling_summary_draft",
    } <= ids


def test_studio_loads_extra_trace_dirs(tmp_path) -> None:
    from taskdive.sandbox import TraceExporter, record_canonical_trace
    from web.app import PROTOTYPES_DIR, create_studio_app

    bundle, _ = record_canonical_trace("window_tiling_summary_draft")
    custom = bundle.model_copy(update={"bundle_id": "custom-live-run"})
    TraceExporter().export_json(custom, tmp_path / "custom-live-run.json")

    app = create_studio_app(
        traces_dir=PROTOTYPES_DIR / "traces",
        extra_traces_dirs=(tmp_path,),
    )
    client = TestClient(app)
    ids = {item["bundle_id"] for item in client.get("/api/sandbox/traces").json()["traces"]}
    assert "custom-live-run" in ids
    assert "invoice_pdf_to_erp" in ids
