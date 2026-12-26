"""Adapt scrubbed trace artifacts to the Judge Replay template."""

from urllib.parse import quote

from taskdive.sandbox.exporter import SandboxTraceBundle

ROUTES = {
    "UIA_FAST_PATH": "UIA",
    "VLM_ROI_CROP": "Vision",
    "EPISODIC_CACHE": "Recovery",
}


def trace_replay(bundle: SandboxTraceBundle) -> dict:
    """Expose only the evidence required by the replay view."""
    endpoint = f"/api/sandbox/traces/{quote(bundle.bundle_id, safe='')}/steps"
    steps = []
    for index, record in enumerate(bundle.steps, start=1):
        if record.hitl_checkpoint is not None:
            checkpoint = record.hitl_checkpoint
            if (
                checkpoint.get("approved") is True
                or checkpoint.get("decision") == "APPROVED"
            ):
                detail = "The recorded checkpoint was approved."
            elif checkpoint.get("approved") is False or checkpoint.get("decision") in (
                "ABORTED",
                "REJECTED",
            ):
                detail = "The recorded checkpoint did not grant approval."
            else:
                detail = "Approval checkpoint recorded."
        else:
            detail = (
                "Verification passed."
                if record.passed
                else "Verification stopped at this step."
            )
        steps.append(
            {
                "name": record.intent,
                "app": bundle.app_name,
                "field": record.target_name or "Recorded step",
                "route": ROUTES.get(record.ground_source, "Unknown"),
                "risk": record.risk_tier,
                "masked": record.sanitized_payload,
                "detail": detail,
                "recovery_note": record.recovery_applied,
                "ms": record.execution_time_ms,
                "image_url": f"{endpoint}/{index}/frame"
                if record.masked_frame_b64
                else None,
                "bounds": record.target_bounds,
            }
        )
    return {
        "name": bundle.title,
        "id": bundle.bundle_id,
        "apps": bundle.app_name,
        "icon": "windows",
        "status": "Scrubbed",
        "scrubbed": True,
        "steps": steps,
    }
