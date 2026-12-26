"""Explicit display projections for recorded examples and the local audit ledger."""

from taskdive.enclave import PIIPatternDetector
from taskdive.schemas import BlockerClass, GroundSource, RiskTier

from .audit_frames import compare_roi, sample_frame
from .workflow_views import positive_metric

ROUTES = {
    GroundSource.UIA_FAST_PATH: "UIA",
    GroundSource.VLM_ROI_CROP: "Vision",
    GroundSource.EPISODIC_CACHE: "Cache",
}
_PII = PIIPatternDetector()


def _mask(text: str) -> str:
    # Keep upstream tokens intact and mask recognizable values in ledger display labels.
    for match in reversed(_PII.detect_in_text(text)):
        text = f"{text[:match.start]}[{match.category}]{text[match.end:]}"
    return text


def _sample_step(item):
    projected = {
        key: _mask(item[key]) if isinstance(item[key], str) else item[key]
        for key in ("name", "app", "field", "masked", "route", "ms", "risk",
                    "detail", "blocker")
        if key in item
    }
    if recovery := item.get("recovery"):
        projected["recovery"] = {
            "resume_step": recovery.get("resume_step"),
            "attempts": [
                {key: _mask(attempt[key]) if key != "number" else attempt[key]
                 for key in ("number", "source", "action", "outcome", "detail")}
                for attempt in recovery["attempts"]
            ],
        }
    return projected


def audit_samples(samples):
    return {
        key: {
            "id": item["id"],
            "name": item["name"],
            "status": item["status"],
            "source": "Recorded example",
            "steps": [_sample_step(step) for step in item["steps"]],
            "egress": None,
        }
        for key, item in samples.items()
    }


def _ledger_step(item, app):
    similarity = item.roi_ssim
    recovery = item.detail.get("recovery_applied")
    blocker = recovery.split(" ", 1)[0] if isinstance(recovery, str) else None
    attempts = item.detail.get("recovery_attempts")
    return {
        "name": _mask(item.intent or item.action_type or "Recorded step"),
        "app": app,
        "route": ROUTES.get(item.ground_source),
        "risk": item.risk_tier if item.risk_tier in tuple(RiskTier) else None,
        "ms": positive_metric(item.latency_ms),
        "verified": item.passed,
        "roi_ssim": similarity if similarity is not None and -1 <= similarity <= 1 else None,
        "recovery_attempts": attempts if type(attempts) is int and attempts >= 0 else None,
        "blocker": blocker if blocker in tuple(BlockerClass) else None,
        "recovery_logged": True if recovery else None,
    }


def audit_ledger_run(run, steps):
    app = _mask(run.window_title)
    status = run.status.replace("_", " ").strip()
    return {
        "id": _mask(run.run_id),
        "name": _mask(run.command),
        "status": _mask(status.capitalize() if status.isupper() else status),
        "source": "Local audit ledger",
        "steps": [_ledger_step(item, app) for item in steps],
        "elapsed": positive_metric(run.metadata.get("elapsed_ms")),
        # A zero is also the default on records without a measurement.
        "egress": positive_metric(run.cloud_egress_kb),
    }


def audit_context(runs, key, step, frame_step=None):
    run = runs.get(key)
    steps = run["steps"] if run else []
    current = steps[step - 1] if 1 <= step <= len(steps) else None
    timings = [item["ms"] for item in steps if item["ms"] is not None]
    roi_score = None
    if frame_step:
        roi_score = compare_roi(sample_frame(frame_step, before=True), sample_frame(frame_step)).similarity
    structured = {}
    if current:
        # Keep ledger free text and arbitrary detail/metadata out of the inspector JSON.
        fields = ("route", "risk", "verified", "roi_ssim", "blocker", "recovery_attempts", "recovery_logged")
        if frame_step:
            fields += ("name", "app", "field", "masked", "recovery")
        structured = {
            "step": step,
            "source": run["source"],
            **{field: current[field] for field in fields if current.get(field) is not None},
        }
        if current["ms"] is not None:
            structured["latency_ms"] = current["ms"]
    return {
        "runs": runs,
        "run": run,
        "key": key,
        "current": current,
        "step": step,
        "frame_available": frame_step is not None,
        "roi_score": roi_score,
        "step_json": structured,
        "timed": len(timings),
        "total_ms": sum(timings),
        "uia": sum(item.get("route") == "UIA" for item in steps),
        "vision": sum(item.get("route") == "Vision" for item in steps),
    }
