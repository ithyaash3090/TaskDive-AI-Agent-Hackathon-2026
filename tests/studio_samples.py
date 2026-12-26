"""Local, read-only Studio previews. Never connect to the desktop agent."""

import json
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from taskdive.hud.examples import SAMPLES as FRAME_SAMPLES

from web.audit_frames import FrameView, sample_frame_png
from web.audit_views import audit_context, audit_samples
from web.scaffolding import create_templates
from web.workflow_views import sample_workflows

ROOT = Path(__file__).resolve().parents[1] / "web"
SAMPLES = ROOT / "prototypes"
RUNS = json.loads((SAMPLES / "runs.json").read_text(encoding="utf-8"))
WORKFLOWS = sample_workflows(RUNS)
AUDIT_SAMPLES = audit_samples(RUNS)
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
approval_templates = create_templates()
APPROVAL_SAMPLES = {
    "read": ("Read only", "Read invoice total", "SAFE_READ", None, "Invoice [INVOICE_ID_1]"),
    "draft": ("Reversible", "Fill mail draft", "REVERSIBLE_UI", None, "Reminder for [INVOICE_ID_1]"),
    "review": ("Approval required", "Send reminder", "EXTERNAL_COMMIT", None, "Reminder for [INVOICE_ID_1]"),
    "editing": ("Editing", "Send reminder", "EXTERNAL_COMMIT", "editing", "Reminder for [INVOICE_ID_1]"),
    "valid": ("Valid edit", "Send reminder", "EXTERNAL_COMMIT", "valid", "Updated reminder for [INVOICE_ID_1]"),
    "invalid": ("Invalid edit", "Send reminder", "EXTERNAL_COMMIT", "invalid", "Updated reminder"),
}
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


@app.get("/hud/approval")
def approval_pill(request: Request, sample: str = "review"):
    if sample not in APPROVAL_SAMPLES:
        raise HTTPException(404, "Unknown Approval Pill sample")
    _, title, tier, validation, payload = APPROVAL_SAMPLES[sample]
    return approval_templates.TemplateResponse(
        request=request,
        name="preview/approval.html",
        context={
            "page": "approval",
            "page_title": "Approval Pill",
            "pages": PAGES,
            "key": "invoice",
            "step": 1,
            "samples": APPROVAL_SAMPLES,
            "sample": sample,
            "action_title": title,
            "risk_tier": tier,
            "consequence": "Mail → Send to [EMAIL_1]" if tier == "EXTERNAL_COMMIT" else "",
            "editing": validation is not None,
            "validation_state": validation,
            "masked_payload": payload,
            "sample_only": True,
            "show_actions": tier == "EXTERNAL_COMMIT",
        },
    )


@app.get("/audit/frame/{run}/{step}/{view}")
def audit_frame(run: str, step: int, view: FrameView):
    if run not in RUNS or not 1 <= step <= len(RUNS[run]["steps"]):
        raise HTTPException(404, "Unknown sample frame")
    return Response(
        sample_frame_png(RUNS[run]["steps"][step - 1], view),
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
    if page == "audit":
        return templates.TemplateResponse(
            request=request,
            name="audit.html",
            context={
                "page": page,
                "pages": PAGES,
                "risks": RISKS,
                **audit_context(AUDIT_SAMPLES, run, step, current),
            },
        )
    return templates.TemplateResponse(
        request=request,
        name=f"{page}.html",
        context={
            "page": page,
            "pages": PAGES,
            "samples": FRAME_SAMPLES if page == "privacy" else (),
            "runs": RUNS,
            "workflow_runs": WORKFLOWS if page == "workflows" else None,
            "key": run,
            "run": selected,
            "step": step,
            "current": current,
            "risks": RISKS,
            "total_ms": sum(item["ms"] for item in steps),
            "trace_cards": RUNS if page == "sandbox" else None,
            "uia": sum(item["route"] == "UIA" for item in steps),
        },
    )
