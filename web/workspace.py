"""Workflow-only pages and local TaskDive draft handoff."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from taskdive.memory.store import TaskDiveMemoryStore

from taskdive.schedules import Schedule

from .workflow_views import ledger_workflow

PAGE = Path(__file__).parent / "templates" / "workspace.html"


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: str = Field(max_length=800)


def workspace_routes(store: TaskDiveMemoryStore, spotlight: Callable) -> APIRouter:
    router = APIRouter()

    @router.get("/workflows")
    def workflows_page():
        return FileResponse(PAGE, headers={"Cache-Control": "no-store"})

    @router.get("/api/workflows")
    def tasks():
        state = spotlight()
        active = state.pop("active", None)
        runs = [run.model_dump() for run in store.list_runs(limit=100)]
        if active:
            runs = [active, *(r for r in runs if r["run_id"] != active["run_id"])]
        return {
            "spotlight": state,
            "tasks": [
                {
                    "id": run["run_id"],
                    "name": run["command"],
                    "status": run["status"],
                    "created": run["created_at_utc"],
                    "live": run is active,
                }
                for run in runs
            ],
        }

    @router.get("/api/workflows/{run_id}")
    def details(run_id: str):
        run, steps = store.get_run_detail(run_id)
        if not run:
            raise HTTPException(404, "Task unavailable.")
        return ledger_workflow(run, steps)

    def check_local(request: Request):
        # Never accept a draft from a different website, a form or a remote host.
        host = request.headers["host"]
        if (
            host.split(":")[0] not in {"localhost", "127.0.0.1"}
            or not request.client
            or request.client.host not in {"127.0.0.1", "::1"}
            or request.headers.get("origin") != f"http://{host}"
            or request.headers.get("x-taskdive") != "workflows"
            or request.headers.get("content-type", "").split(";")[0]
            != "application/json"
        ):
            raise HTTPException(403, "Open Workflows on this PC.")

    @router.post("/api/schedules/list")
    def schedules(request: Request):
        check_local(request)
        return [
            {"id": key, **spec.model_dump(), "due": due}
            for key, spec, due in store.schedules()
        ]

    @router.post("/api/schedules")
    def schedule(request: Request, spec: Schedule):
        check_local(request)
        due = spec.next_at(datetime.now().replace(second=0, microsecond=0))
        if not due:
            raise HTTPException(
                422, "Choose dates with at least one future occurrence."
            )
        if len(spec.command.encode("utf-16-le")) // 2 > spotlight().get("limit", 800):
            raise HTTPException(422, "Shorten the task to fit in TaskDive.")
        store.add_schedule(spec, due)
        return {"due": due}

    @router.post("/api/schedules/{key}/remove")
    def remove(request: Request, key: int):
        check_local(request)
        store.remove_schedule(key)
        return {"removed": True}

    @router.post("/api/spotlight")
    def present(request: Request, draft: Draft):
        check_local(request)
        if draft.command and not draft.command.isprintable():
            raise HTTPException(422, "Use one line of text for TaskDive.")
        result = spotlight(draft.command.strip())
        if not result["connected"]:
            raise HTTPException(503, "Start TaskDive on this PC and try again.")
        if "error" in result:
            raise HTTPException(409, result["error"])
        return {"presented": True}

    return router
