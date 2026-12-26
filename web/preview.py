"""Local, read-only Studio previews. Never connect to the desktop agent."""

import json
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from taskdive.hud.examples import SAMPLES as FRAME_SAMPLES

from .audit_frames import compare_roi, png, sample_frame

ROOT = Path(__file__).resolve().parent
SAMPLES = ROOT / "prototypes"
RUNS = json.loads((SAMPLES / "runs.json").read_text(encoding="utf-8"))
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
templates = Jinja2Templates(directory=ROOT / "templates" / "preview")
app = FastAPI(openapi_url=None)
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")


@app.middleware("http")
async def local_resources(request: Request, call_next):
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; connect-src 'none'; object-src 'none'; "
        "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
    )
    return response


@app.get("/")
def home():
    return RedirectResponse("/workflows")


@app.get("/design")
def design():
    return FileResponse(SAMPLES / "design.html")


@app.get("/hud")
def hud():
    return FileResponse(SAMPLES / "hud.html")


@app.get("/audit/frame/{run}/{step}/{view}")
def audit_frame(run: str, step: int, view: Literal["masked", "raw", "before", "delta"]):
    if run not in RUNS or not 1 <= step <= len(RUNS[run]["steps"]):
        raise HTTPException(404, "Unknown sample frame")
    item = RUNS[run]["steps"][step - 1]
    after = sample_frame(item, raw=view == "raw")
    if view in ("before", "delta"):
        before = sample_frame(item, before=True)
        after = before if view == "before" else compare_roi(before, after).heatmap
    return Response(
        png(after),
        media_type="image/png",
        headers={"Cache-Control": "no-store"} if view == "raw" else {},
    )


@app.get("/{page}")
def studio(request: Request, page: str, run: str = "invoice", step: int | None = None):
    if page not in PAGES or run not in RUNS:
        raise HTTPException(404, "Unknown preview or sample run")
    selected = RUNS[run]
    steps = selected["steps"]
    if step is None:
        step = 1 if page == "sandbox" else len(steps)
    if not 1 <= step <= len(steps):
        raise HTTPException(404, "Unknown sample step")
    current = steps[step - 1]
    roi_score = None
    if page == "audit":
        roi_score = compare_roi(
            sample_frame(current, before=True), sample_frame(current)
        ).similarity
    return templates.TemplateResponse(
        request=request,
        name=f"{page}.html",
        context={
            "page": page,
            "pages": PAGES,
            "samples": FRAME_SAMPLES if page == "privacy" else (),
            "runs": RUNS,
            "key": run,
            "run": selected,
            "step": step,
            "current": current,
            "roi_score": roi_score,
            "risks": RISKS,
            "total_ms": sum(item["ms"] for item in steps),
            "uia": sum(item["route"] == "UIA" for item in steps),
        },
    )
