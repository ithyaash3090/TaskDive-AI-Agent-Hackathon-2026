"""Live FastAPI Studio backend (/workflows, /audit, and JSON telemetry APIs)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel, Field

from taskdive.bus import InMemoryEventBus
from taskdive.memory.store import AuditRunRecord, TaskDiveMemoryStore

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
) -> FastAPI:
    """Create the FastAPI Studio application wired to TaskDiveMemoryStore."""
    store = memory_store or TaskDiveMemoryStore(":memory:")
    event_bus = bus or InMemoryEventBus()
    templates = Jinja2Templates(directory=ROOT / "templates" / "preview")
    sample_runs = _load_sample_runs()

    app = FastAPI(title="TaskDive Studio", openapi_url=None)
    app.state.memory_store = store
    app.state.event_bus = event_bus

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

        roi_score = float(current.get("roi_ssim", 1.0)) if page == "audit" else None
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
                "roi_score": roi_score,
                "risks": RISKS,
                "total_ms": sum(int(item.get("ms", 0)) for item in steps_list),
                "uia": sum(item.get("route") == "UIA" for item in steps_list),
            },
        )

    @app.get("/workflows")
    def workflows_page(
        request: Request, run: str | None = None, step: int | None = None
    ) -> Any:
        return _render_page(request, "workflows", run_id=run, step=step)

    @app.get("/audit")
    def audit_page(
        request: Request, run: str | None = None, step: int | None = None
    ) -> Any:
        return _render_page(request, "audit", run_id=run, step=step)

    return app


app = create_studio_app()
