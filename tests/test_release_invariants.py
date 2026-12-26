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
