"""Local, read-only Studio previews. Never connect to the desktop agent."""

import json
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from taskdive.hud.examples import SAMPLES as FRAME_SAMPLES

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
            "current": steps[step - 1],
            "risks": RISKS,
            "total_ms": sum(item["ms"] for item in steps),
            "uia": sum(item["route"] == "UIA" for item in steps),
        },
    )
