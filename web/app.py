"""Live FastAPI Studio backend (/workflows, /audit, and JSON telemetry APIs)."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from taskdive.bus import InMemoryEventBus
from taskdive.memory.store import AuditRunRecord, TaskDiveMemoryStore
from taskdive.sandbox.exporter import (
    SandboxTraceBundle,
    TraceExporter,
    decode_frame_b64,
)

from .audit_frames import sample_frame_png
from .audit_views import audit_context, audit_ledger_run, audit_samples
from .workflow_views import ledger_workflow, sample_workflows

ROOT = Path(__file__).resolve().parent
PROTOTYPES_DIR = ROOT / "prototypes"
PAGES = {
    "workflows": ("Workflows", "grid"),
    "audit": ("Audit inspector", "list"),
    "sandbox": ("Judge replay", "play"),
    "privacy": ("Frame comparison", "shield"),
}
RISKS = {
    "SAFE_READ": "Read only",
    "REVERSIBLE_UI": "Reversible",
    "EXTERNAL_COMMIT": "Approval required",
}


class CreateRunRequest(BaseModel):
    """Payload to record a new sanitized workflow run via /api/runs."""

    run_id: str = Field(min_length=1)
    command: str = Field(min_length=1)
    window_title: str = ""
    status: str = "QUEUED"
    metadata: dict[str, Any] = Field(default_factory=dict)


def _load_sample_runs() -> dict[str, Any]:
    sample_file = PROTOTYPES_DIR / "runs.json"
    if not sample_file.is_file():
        return {}
    return json.loads(sample_file.read_text(encoding="utf-8"))


def create_studio_app(
    memory_store: TaskDiveMemoryStore | None = None,
    bus: InMemoryEventBus | None = None,
    traces_dir: Path | str | None = PROTOTYPES_DIR / "traces",
) -> FastAPI:
    """Create the FastAPI Studio application wired to TaskDiveMemoryStore."""
    store = memory_store or TaskDiveMemoryStore(":memory:")
    event_bus = bus or InMemoryEventBus()
    templates = Jinja2Templates(directory=ROOT / "templates" / "preview")
    sample_runs = _load_sample_runs()
    workflow_samples = sample_workflows(sample_runs)
    recorded_audits = audit_samples(sample_runs)
    exporter = TraceExporter()
    trace_cache: dict[str, SandboxTraceBundle] = {}
    traces_root = Path(traces_dir) if traces_dir is not None else None
    if traces_root is not None and traces_root.is_dir():
        for p in sorted(traces_root.glob("*.json")):
            bundle = exporter.load_bundle(p)
            trace_cache[bundle.bundle_id] = bundle

    app = FastAPI(title="TaskDive Studio", openapi_url=None)
    app.state.memory_store = store
    app.state.event_bus = event_bus
    app.state.trace_cache = trace_cache

    static_dir = ROOT / "static"
    if static_dir.is_dir():
        app.mount("/static", StaticFiles(directory=static_dir), name="static")

    @app.middleware("http")
    async def zero_egress_csp(request: Request, call_next: Any) -> Any:
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; connect-src 'self'; object-src 'none'; "
            "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
        )
        return response

    @app.get("/")
    def home() -> RedirectResponse:
        return RedirectResponse("/workflows")

    @app.get("/api/health")
    def api_health() -> dict[str, Any]:
        return {"status": "ok", "zero_egress_kb": 0}

    @app.get("/api/telemetry")
    def api_telemetry() -> dict[str, Any]:
        summary = store.telemetry_summary()
        summary["bus_history_count"] = len(event_bus.history())
        return summary

    @app.get("/api/runs")
    def api_list_runs(limit: int = 50) -> dict[str, Any]:
        runs = [r.model_dump() for r in store.list_runs(limit=limit)]
        return {"runs": runs, "count": len(runs)}

    @app.post("/api/runs", status_code=201)
    def api_create_run(req: CreateRunRequest) -> dict[str, Any]:
        record = AuditRunRecord(
            run_id=req.run_id,
            command=req.command,
            window_title=req.window_title,
            status=req.status,
            cloud_egress_kb=0.0,
            metadata=req.metadata,
        )
        store.record_run(record)
        return {"run": record.model_dump()}

    @app.get("/api/runs/{run_id}")
    def api_run_detail(run_id: str) -> dict[str, Any]:
        run, steps = store.get_run_detail(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Unknown run_id '{run_id}'")
        return {
            "run": run.model_dump(),
            "steps": [s.model_dump() for s in steps],
        }

    @app.get("/api/recovery")
    def api_list_recovery() -> dict[str, Any]:
        plans = [p.model_dump(mode="json") for p in store.list_recovery_plans()]
        return {"recovery_plans": plans, "count": len(plans)}

    def _render_page(
        request: Request,
        page: str,
        run_id: str | None = None,
        step: int | None = None,
    ) -> Any:
        runs_map: dict[str, Any] = dict(sample_runs)
        db_runs = store.list_runs(limit=20)
        for r in db_runs:
            _, db_steps = store.get_run_detail(r.run_id)
            rendered_steps = [
                {
                    "title": s.intent,
                    "action": s.action_type,
                    "risk": s.risk_tier or "REVERSIBLE_UI",
                    "route": "UIA" if s.ground_source == "UIA_FAST_PATH" else "VLM",
                    "ms": int(round(s.latency_ms)),
                    "target": s.step_id,
                }
                for s in db_steps
            ]
            if not rendered_steps:
                rendered_steps = [
                    {
                        "title": r.status.title(),
                        "action": "read",
                        "risk": "SAFE_READ",
                        "route": "UIA",
                        "ms": 0,
                        "target": "pending",
                    }
                ]
            runs_map[r.run_id] = {
                "title": r.command,
                "app": r.window_title or "Desktop",
                "steps": rendered_steps,
            }

        selected_key = (
            run_id if (run_id and run_id in runs_map) else next(iter(runs_map), "")
        )
        selected = runs_map.get(
            selected_key, {"title": "Empty", "app": "Desktop", "steps": []}
        )
        steps_list = selected.get("steps", [])
        step_idx = (
            step
            if (step is not None and 1 <= step <= len(steps_list))
            else max(1, len(steps_list))
        )
        current = steps_list[step_idx - 1] if steps_list else {}

        return templates.TemplateResponse(
            request=request,
            name=f"{page}.html",
            context={
                "page": page,
                "pages": PAGES,
                "samples": (),
                "runs": runs_map,
                "key": selected_key,
                "run": selected,
                "step": step_idx,
                "current": current,
                "risks": RISKS,
                "total_ms": sum(int(item.get("ms", 0)) for item in steps_list),
                "uia": sum(item.get("route") == "UIA" for item in steps_list),
            },
        )

    @app.get("/workflows")
    def workflows_page(
        request: Request, run: str | None = None, step: int | None = None
    ) -> Any:
        # Keep the ledger and recorded examples labeled even if their IDs overlap.
        ledger = {}
        for entry in store.list_runs(limit=20):
            record, records = store.get_run_detail(entry.run_id)
            if record is not None:
                ledger[record.run_id] = ledger_workflow(record, records)
        if run and run not in ledger:
            record, records = store.get_run_detail(run)
            if record is not None:
                ledger[run] = ledger_workflow(record, records)

        runs = {**ledger, **{key: item for key, item in workflow_samples.items() if key not in ledger}}
        key = run if run in runs else next(iter(ledger), "")
        selected = runs.get(key)
        step_count = len(selected["steps"]) if selected else 0
        current_step = step if step is not None and 1 <= step <= step_count else step_count
        return templates.TemplateResponse(
            request=request,
            name="workflows.html",
            context={
                "page": "workflows",
                "pages": {slug: item for slug, item in PAGES.items() if slug != "privacy"},
                "key": key,
                "step": current_step,
                "risks": RISKS,
                "ledger_view": True,
                "workflow_runs": runs,
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/audit")
    def audit_page(
        request: Request, run: str | None = None, step: int | None = None
    ) -> Any:
        available = {}
        frame_step = None
        error = None
        key = run or ""
        try:
            available = {item.run_id: audit_ledger_run(item, ()) for item in store.list_runs(limit=20)}
            key = key or next(iter(available), "")
            record, records = store.get_run_detail(key) if key else (None, [])
            if record:
                available[key] = audit_ledger_run(record, records)
            available = {**recorded_audits, **available}
            if key and key not in available:
                error = "This run is unavailable. Choose another run."
        except sqlite3.Error:
            available = {}
            error = "The audit ledger could not be read. Reload Audit Inspector to try again."

        selected = available.get(key)
        count = len(selected["steps"]) if selected else 0
        index = step if step is not None and 1 <= step <= count else count
        if selected and selected is recorded_audits.get(key) and index:
            frame_step = sample_runs[key]["steps"][index - 1]
        return templates.TemplateResponse(
            request=request,
            name="audit.html",
            context={
                "page": "audit",
                "pages": {slug: item for slug, item in PAGES.items() if slug != "privacy"},
                "risks": RISKS,
                "ledger_view": True,
                "audit_error": error,
                **audit_context(available, key if selected else "", index, frame_step),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.get("/audit/frame/{run}/{step}/{view}")
    def audit_frame(run: str, step: int, view: Literal["masked", "raw", "before", "delta"]):
        sample = sample_runs.get(run)
        if not sample or not 1 <= step <= len(sample["steps"]):
            raise HTTPException(404, "Unknown sample frame")
        return Response(
            sample_frame_png(sample["steps"][step - 1], view),
            media_type="image/png",
            headers={"Cache-Control": "no-store"} if view == "raw" else {},
        )

    @app.get("/sandbox")
    def sandbox_page(
        request: Request, run: str | None = None, step: int | None = None
    ) -> Any:
        return _render_page(request, "sandbox", run_id=run, step=step or 1)

    @app.get("/api/sandbox/traces")
    def api_list_sandbox_traces() -> dict[str, Any]:
        items = [
            {
                "bundle_id": b.bundle_id,
                "run_id": b.run_id,
                "title": b.title,
                "app_name": b.app_name,
                "step_count": len(b.steps),
                "zero_egress_verified": b.zero_egress_verified,
                "roi_telemetry": b.roi_telemetry.model_dump(),
            }
            for b in trace_cache.values()
        ]
        return {"traces": items, "count": len(items)}

    @app.post("/api/sandbox/traces", status_code=201)
    def api_register_sandbox_trace(bundle: SandboxTraceBundle) -> dict[str, Any]:
        trace_cache[bundle.bundle_id] = bundle
        if traces_root is not None:
            exporter.export_json(bundle, traces_root / f"{bundle.bundle_id}.json")
        return {"bundle_id": bundle.bundle_id, "step_count": len(bundle.steps)}

    @app.get("/api/sandbox/traces/{bundle_id}")
    def api_get_sandbox_trace(bundle_id: str) -> dict[str, Any]:
        bundle = trace_cache.get(bundle_id)
        if bundle is None:
            raise HTTPException(
                status_code=404, detail=f"Unknown trace bundle '{bundle_id}'"
            )
        return bundle.model_dump()

    @app.get("/api/sandbox/traces/{bundle_id}/steps/{step_index}/frame")
    def api_get_sandbox_step_frame(bundle_id: str, step_index: int) -> Response:
        bundle = trace_cache.get(bundle_id)
        if bundle is None:
            raise HTTPException(
                status_code=404, detail=f"Unknown trace bundle '{bundle_id}'"
            )
        if not 1 <= step_index <= len(bundle.steps):
            raise HTTPException(
                status_code=404, detail=f"Unknown step_index {step_index}"
            )
        png_bytes = decode_frame_b64(bundle.steps[step_index - 1].masked_frame_b64)
        if png_bytes is None:
            raise HTTPException(
                status_code=404, detail="No scrubbed frame recorded for this step"
            )
        return Response(content=png_bytes, media_type="image/png")

    return app


app = create_studio_app()
