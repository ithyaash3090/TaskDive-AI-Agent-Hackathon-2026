"""Check the source-specific telemetry and privacy projection for Audit Inspector."""

from taskdive.memory.store import AuditRunRecord, AuditStepRecord
from web.audit_views import audit_context, audit_ledger_run


def test_audit_empty_ledger_does_not_infer_steps_or_zero_egress():
    record = AuditRunRecord(run_id="TD-1", command="Inspect record")
    run = audit_ledger_run(record, [])
    view = audit_context({"run": run}, "run", 0)
    assert run["egress"] is None
    assert view["timed"] == 0
    assert view["current"] is None
    assert not view["frame_available"]


def test_audit_json_allows_telemetry_without_copying_arbitrary_detail():
    record = AuditRunRecord(run_id="TD-1", command="Inspect [EMAIL_1]")
    item = AuditStepRecord(
        run_id="TD-1", step_id="step1", intent="Inspect ACCT-01234", action_type="read",
        risk_tier="unknown", ground_source="unknown", latency_ms=3.125,
        passed=True, roi_ssim=0.9,
        detail={"recovery_attempts": 3, "recovery_applied": "SPINNER_WAIT raw@example.test",
                "sanitized_payload": "[EMAIL_1]", "secret": "raw@example.test"},
    )
    run = audit_ledger_run(record, [item])
    view = audit_context({"run": run}, "run", 1)
    assert run["name"] == "Inspect [EMAIL_1]"
    assert view["current"]["name"] == "Inspect [ACCOUNT]"
    assert view["total_ms"] == 3.125
    assert view["uia"] == view["vision"] == 0
    assert view["step_json"] == {
        "step": 1,
        "source": "Local audit ledger",
        "verified": True,
        "roi_ssim": 0.9,
        "blocker": "SPINNER_WAIT",
        "recovery_attempts": 3,
        "recovery_logged": True,
        "latency_ms": 3.125,
    }
