"""Workflow-only pages and local TaskDive draft handoff."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, ConfigDict, Field

from taskdive.memory.store import TaskDiveMemoryStore

from taskdive.schedules import Schedule

from .activity import activity, spreadsheet
from .widgets import installed_apps, validate_widget
from .workflow_views import ledger_workflow

PAGE = Path(__file__).parent / "templates" / "workspace.html"


class Draft(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: str = Field(max_length=800)
    widget: str | None = None


class ScheduledDraft(Schedule):
    widget: str | None = Field(default=None, exclude=True)


def workspace_routes(store: TaskDiveMemoryStore, spotlight: Callable) -> APIRouter:
    router = APIRouter()

    @router.get("/workflows")
    def workflows_page():
        return FileResponse(PAGE, headers={"Cache-Control": "no-store"})

    @router.get("/api/workflows")
    def tasks(request: Request):
        state = spotlight()
        active = state.pop("active", None)
        # Legacy consumers get only safe audit labels. Private queue text needs
        # a local request with the custom header (cross-origin requests preflight).
        if request.headers.get("x-taskdive") != "workflows":
            runs = [run.model_dump() for run in store.list_runs(limit=100)]
            if active:
                runs = [
                    active,
                    *(run for run in runs if run["run_id"] != active["run_id"]),
                ]
            hidden = store.hidden_activity()
            return {
                "spotlight": state,
                "tasks": [
                    dict(
                        id=run["run_id"],
                        name=run["command"],
                        status=run["status"],
                        created=run["created_at_utc"],
                        live=run is active,
                    )
                    for run in runs
                    if run["run_id"] not in hidden
                ],
            }
        if not request.client or request.client.host not in {"127.0.0.1", "::1"}:
            raise HTTPException(403, "Open Workflows on this PC.")
        return {"spotlight": state, "tasks": activity(store, active)}

    @router.post("/api/activity/clear")
    def clear(request: Request, ids: list[str]):
        check_local(request)
        # Only clear the confirmed snapshot. Never hide a later arrival.
        requested = set(ids)
        eligible = [
            item["id"]
            for item in activity(store, spotlight().get("active"))
            if item["id"] in requested
            and not item.get("queue")
            and not item.get("live")
            and item["status"].upper()
            in {
                "COMPLETED",
                "FAILED",
                "INTERRUPTED",
                "CANCELLED",
                "CANCELED",
                "MISSED",
                "DELIVERED",
                "PRESENTED",
                "EXPIRED",
                "REPLACED",
                "DISPATCHED",
            }
        ]
        store.clear_activity(eligible)
        return {"cleared": eligible}

    @router.post("/api/activity/xlsx")
    def xlsx(request: Request, rows: list[list[str]]):
        check_local(request)
        return Response(
            spreadsheet(rows),
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )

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

    @router.post("/api/apps")
    def apps(request: Request):
        check_local(request)
        return installed_apps()

    @router.post("/api/schedules/list")
    def schedules(request: Request):
        check_local(request)
        return [
            {"id": key, **spec.model_dump(), "due": due}
            for key, spec, due in store.schedules()
        ]

    @router.post("/api/schedules")
    def schedule(request: Request, spec: ScheduledDraft):
        check_local(request)
        validate_widget(spec.widget, spec.command)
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
        validate_widget(draft.widget, draft.command)
        result = spotlight(draft.command.strip())
        if not result["connected"]:
            raise HTTPException(503, "Start TaskDive on this PC and try again.")
        if "error" in result:
            raise HTTPException(409, result["error"])
        return {"presented": True}

    return router
