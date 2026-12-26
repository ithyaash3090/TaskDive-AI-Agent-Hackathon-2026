"""Prepare Workflow Studio display data from the sample and ledger contracts."""

from math import isfinite

from taskdive.memory.store import AuditRunRecord, AuditStepRecord

GROUNDING = {
    "UIA_FAST_PATH": "UIA",
    "VLM_ROI_CROP": "Vision crop",
    "EPISODIC_CACHE": "Recovery cache",
}


def sample_workflows(runs):
    return {
        key: {
            "id": run["id"],
            "name": run["name"],
            "apps": run["apps"],
            "icon": run["icon"],
            "status": run["status"],
            "source": "sample",
            "steps": run["steps"],
            "step_ms": sum(step["ms"] for step in run["steps"]),
        }
        for key, run in runs.items()
    }


def _positive_metric(value):
    if type(value) is int and value > 0:
        return value
    if type(value) is float and isfinite(value) and value > 0:
        return value
    return None


def ledger_workflow(run: AuditRunRecord, records: list[AuditStepRecord]):
    status = run.status.replace("_", " ").strip()
    if status.isupper():
        status = status.capitalize()
    steps = [
        {
            "name": item.intent or item.action_type or item.step_id,
            "risk": item.risk_tier,
            "route": GROUNDING.get(item.ground_source),
            "ms": _positive_metric(item.latency_ms),
        }
        for item in records
    ]
    timings = [step["ms"] for step in steps if step["ms"] is not None]
    return {
        "id": run.run_id,
        "name": run.command,
        "apps": run.window_title,
        "icon": "list",
        "status": status or "Status unavailable",
        "source": "ledger",
        "steps": steps,
        "timed_steps": len(timings),
        "step_ms": sum(timings) if timings else None,
        "elapsed_ms": _positive_metric(run.metadata.get("elapsed_ms")),
        # A zero is also written for newly created runs before there is any measurement.
        "egress_kb": _positive_metric(run.cloud_egress_kb),
    }
