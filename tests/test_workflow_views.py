"""Check that Workflow Studio displays the telemetry its sources provide."""

from taskdive.memory.store import AuditRunRecord, AuditStepRecord
from tests.studio_samples import RUNS
from web.workflow_views import ledger_workflow, sample_workflows


def test_sample_workflows_retain_status_and_source_timing():
    views = sample_workflows(RUNS)
    for key, run in RUNS.items():
        view = views[key]
        assert view["status"] == run["status"]
        assert view["source"] == "sample"
        assert view["step_ms"] == sum(item["ms"] for item in run["steps"])


def test_ledger_workflow_leaves_unavailable_metrics_and_grounding_unset():
    run = AuditRunRecord(
        run_id="LED-01", command="Check accounts", status="AWAITING_APPROVAL",
        metadata={"elapsed_ms": "unknown"},
    )
    empty = ledger_workflow(run, [])
    assert empty["status"] == "Awaiting approval"
    assert empty["steps"] == []
    assert empty["step_ms"] is empty["elapsed_ms"] is empty["egress_kb"] is None
    steps = [
        AuditStepRecord(run_id=run.run_id, step_id="one", intent="Read total", action_type="read"),
        AuditStepRecord(
            run_id=run.run_id, step_id="two", intent="Set amount", action_type="fill",
            risk_tier="REVERSIBLE_UI", ground_source="EPISODIC_CACHE", latency_ms=14.25,
        ),
    ]
    recorded = run.model_copy(update={"cloud_egress_kb": 2.5, "metadata": {"elapsed_ms": 27.5}})
    view = ledger_workflow(recorded, steps)
    assert view["steps"][0]["route"] is view["steps"][0]["ms"] is None
    assert not view["steps"][0]["risk"]
    assert view["steps"][1]["route"] == "Recovery cache"
    assert view["timed_steps"] == 1
    assert view["step_ms"] == 14.25
    assert view["elapsed_ms"] == 27.5
    assert view["egress_kb"] == 2.5
