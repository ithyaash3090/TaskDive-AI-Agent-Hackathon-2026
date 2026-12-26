"""Canonical end-to-end multi-app trace recorder and verifier."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import cv2
import httpx
import numpy as np
from pydantic import BaseModel, Field

from taskdive import (
    AgentState,
    BoundingBox,
    EventTopic,
    GroundSource,
    InMemoryEventBus,
    UIElementNode,
    VLMConfig,
)
from taskdive.agents import (
    ClosedLoopRunResult,
    ClosedLoopRuntime,
    ClosedLoopStepRecord,
    InMemoryRecoveryCache,
    OSKinematicsExecutor,
    PlannerAgent,
    RecoveryAgent,
    StateVerifier,
)
from taskdive.enclave import OCRWord, PIIEnclave
from taskdive.graph import (
    HybridGroundingRouter,
    LlamaServerClient,
    LlamaVLMGrounder,
    UIATreeSnapshot,
    WindowGeometry,
)
from taskdive.guard import PolicyGate, ZeroEgressMonitor
from taskdive.memory.store import AuditRunRecord, AuditStepRecord, TaskDiveMemoryStore
from taskdive.sandbox.exporter import (
    SandboxTraceBundle,
    TraceExporter,
    decode_frame_b64,
)
from taskdive.schemas import ApprovalDecision

CANONICAL_TRACE_IDS = (
    "invoice_pdf_to_erp",
    "spreadsheet_reconciliation",
    "window_tiling_summary_draft",
)

DEFAULT_TRACES_DIR = (
    Path(__file__).resolve().parents[2] / "web" / "prototypes" / "traces"
)

_FORBIDDEN_TRACE_SECRETS = (
    "vendor@northwind.test",
    "northwind.test",
    "INV-4092",
    "INV-7712",
)
_RAW_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")


class TraceVerificationResult(BaseModel):
    """Validation report for a scrubbed canonical SandboxTraceBundle."""

    bundle_id: str
    passed: bool
    errors: list[str] = Field(default_factory=list)
    step_count: int = Field(default=0, ge=0)
    tier1_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    cloud_egress_kb: float = Field(default=0.0, ge=0.0)


class SQLiteAuditLedgerAdapter:
    """Bridges ClosedLoopRuntime events & records into TaskDiveMemoryStore."""

    def __init__(
        self,
        store: TaskDiveMemoryStore,
        bus: InMemoryEventBus,
    ) -> None:
        self.store = store
        self.bus = bus
        self._hitl: dict[str, dict[str, Any]] = {}
        self._recovery: dict[str, str] = {}
        self.masked_frames: dict[str, np.ndarray] = {}

    def record_approval(
        self, step_id: str, checkpoint: dict[str, Any]
    ) -> None:
        """Record HITL checkpoint details for a gated step."""
        self._hitl[step_id] = checkpoint

    def capture_step_frame(self, step_id: str, masked_bgr: np.ndarray) -> None:
        """Attach the masked post-execution frame for replay export."""
        self.masked_frames[step_id] = masked_bgr.copy()

    def record_step(self, run_id: str, record: ClosedLoopStepRecord) -> None:
        """Persist a ClosedLoopStepRecord cleanly into SQLite step_events."""
        rec_events = self.bus.history(
            topic=EventTopic.RECOVERY_APPLIED, run_id=run_id
        )
        for ev in rec_events:
            sid = str(ev.payload.get("step_id", ""))
            if sid == record.step_id:
                blocker = ev.payload.get("blocker", "UNKNOWN")
                source = ev.payload.get("source", "heuristic")
                attempt = ev.payload.get("attempt", 1)
                self._recovery[sid] = f"{blocker} ({source}, attempt {attempt})"

        detail: dict[str, Any] = {
            "target_name": record.target_name,
            "sanitized_payload": record.sanitized_payload,
            "attempts": record.attempts,
            "recovery_attempts": record.recovery_attempts,
        }
        if record.target_bounds is not None:
            detail["target_bounds"] = record.target_bounds.model_dump()
        if record.step_id in self._hitl:
            detail["hitl_checkpoint"] = self._hitl[record.step_id]
        if record.step_id in self._recovery:
            detail["recovery_applied"] = self._recovery[record.step_id]

        self.store.record_step(
            AuditStepRecord(
                run_id=run_id,
                step_id=record.step_id,
                intent=record.intent or record.action_type,
                action_type=record.action_type,
                risk_tier=record.risk_tier.value,
                ground_source=record.ground_source.value,
                roi_ssim=record.roi_ssim,
                passed=record.verified,
                latency_ms=record.latency_ms,
                detail=detail,
            )
        )

    def record_run(self, result: ClosedLoopRunResult) -> None:
        """Persist the summary ClosedLoopRunResult into SQLite runs."""
        self.store.record_run(
            AuditRunRecord(
                run_id=result.run_id,
                command=result.sanitized_command,
                window_title="Multi-App Canonical Trace",
                status=result.final_state.value,
                cloud_egress_kb=result.egress_report.cloud_egress_kb,
                metadata={
                    "steps_executed": result.steps_executed,
                    "steps_verified": result.steps_verified,
                    "recovery_attempts": result.recovery_attempts,
                    "elapsed_ms": result.elapsed_ms,
                },
            )
        )


class _CanonicalBackend:
    """In-memory OS backend that mutates compact synthetic desktop frames."""

    def __init__(self, on_action: Callable[[str, tuple[int, int] | str], None]) -> None:
        self.calls: list[tuple[str, object]] = []
        self._on_action = on_action

    def move_to(self, x: int, y: int, duration: float = 0.12) -> None:
        self.calls.append(("move_to", (x, y)))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.calls.append(("click", (x, y)))
        self._on_action("click", (x, y))

    def write_text(self, text: str, interval: float = 0.01) -> None:
        self.calls.append(("write_text", text))
        self._on_action("write_text", text)

    def press_key(self, key: str) -> None:
        self.calls.append(("press_key", key))
        self._on_action("press_key", key)

    def hotkey(self, *keys: str) -> None:
        self.calls.append(("hotkey", keys))

    def scroll(
        self, clicks: int, x: int | None = None, y: int | None = None
    ) -> None:
        self.calls.append(("scroll", clicks))


def _make_canvas(title: str) -> np.ndarray:
    frame = np.full((240, 320, 3), 244, dtype=np.uint8)
    cv2.rectangle(frame, (0, 0), (320, 26), (34, 42, 66), -1)
    cv2.putText(
        frame,
        title[:28],
        (8, 18),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.45,
        (255, 255, 255),
        1,
    )
    return frame


def _draw_box(
    frame: np.ndarray,
    box: BoundingBox,
    color: tuple[int, int, int],
    label: str = "",
) -> None:
    cv2.rectangle(frame, (box.x, box.y), (box.right, box.bottom), color, -1)
    if label:
        cv2.putText(
            frame,
            label[:24],
            (box.x + 4, box.y + max(14, box.height // 2)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.35,
            (255, 255, 255),
            1,
        )


def _run_closed_loop_trace(
    *,
    scenario_id: str,
    title: str,
    app_name: str,
    command: str,
    steps_payload: list[dict[str, Any]],
    vlm_target_box: list[int] | None,
    uia_provider: Callable[[], UIATreeSnapshot],
    ocr_words: list[OCRWord],
    frame: np.ndarray,
    on_action: Callable[[str, tuple[int, int] | str], None],
    store: TaskDiveMemoryStore,
) -> tuple[SandboxTraceBundle, ClosedLoopRunResult]:
    def handler(request: httpx.Request) -> httpx.Response:
        req = json.loads(request.content.decode("utf-8"))
        sys_prompt = req["messages"][0]["content"]
        if "Tier-2 Vision Grounding" in sys_prompt and vlm_target_box is not None:
            body = {
                "found": True,
                "label": "Invoice Total",
                "control_type": "Text",
                "bbox_1000": vlm_target_box,
                "grid_cell": "E3",
                "confidence": 0.94,
                "reason": "Located invoice balance inside cropped tile",
            }
        else:
            body = {"steps": steps_payload}
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": json.dumps(body)}}]},
        )

    client = LlamaServerClient(
        VLMConfig.for_preset("balanced"),
        transport=httpx.MockTransport(handler),
    )
    bus = InMemoryEventBus()
    enclave = PIIEnclave(ocr_fn=lambda _: list(ocr_words), bus=bus)
    adapter = SQLiteAuditLedgerAdapter(store=store, bus=bus)

    def _capture_on_verify(ev: Any) -> None:
        if ev.payload.get("passed") is True:
            sid = str(ev.payload.get("step_id", ""))
            if sid:
                masked, _ = enclave.process_frame(frame)
                adapter.capture_step_frame(sid, masked)

    bus.subscribe(EventTopic.STATE_VERIFIED, _capture_on_verify)

    router = HybridGroundingRouter(
        vlm_grounder=LlamaVLMGrounder(client),
        bus=bus,
    )
    planner = PlannerAgent(client=client, enclave=enclave, bus=bus)
    policy_gate = PolicyGate(bus=bus)
    backend = _CanonicalBackend(on_action=on_action)
    executor = OSKinematicsExecutor(
        vault=enclave.vault, policy_gate=policy_gate, backend=backend, bus=bus
    )
    verifier = StateVerifier(ssim_change_threshold=0.985)
    recovery = RecoveryAgent(
        store=InMemoryRecoveryCache(),
        executor=executor,
        router=router,
        bus=bus,
        sleep_fn=lambda _: None,
    )
    egress = ZeroEgressMonitor(bus=bus)
    runtime = ClosedLoopRuntime(
        enclave=enclave,
        router=router,
        planner=planner,
        policy_gate=policy_gate,
        executor=executor,
        verifier=verifier,
        recovery=recovery,
        egress_monitor=egress,
        audit_ledger=adapter,
        bus=bus,
        max_recovery_attempts=2,
    )

    def approve_hitl(step: Any, ev: Any) -> ApprovalDecision:
        adapter.record_approval(
            step.step_id,
            {
                "decision": "APPROVED",
                "risk_tier": RiskTier_str(step),
                "target": step.target.name if step.target else "",
                "sanitized_payload": step.sanitized_payload,
                "request_id": ev.payload.get("request_id", ""),
            },
        )
        return ApprovalDecision(step_id=step.step_id, approved=True)

    run_id = f"trace-{scenario_id}"
    with client, planner, runtime:
        result = runtime.run(
            command=command,
            frame_provider=lambda: frame,
            uia_provider=uia_provider,
            review_handler=approve_hitl,
            window_title=app_name,
            app_signature=app_name,
            run_id=run_id,
        )

    bundle = TraceExporter().export_from_memory(
        store,
        run_id,
        bundle_id=scenario_id,
        masked_frames=adapter.masked_frames,
    )
    bundle = bundle.model_copy(update={"title": title, "app_name": app_name})
    return bundle, result


def RiskTier_str(step: Any) -> str:
    return step.risk_tier.value if step.risk_tier is not None else "REVERSIBLE_UI"


def _record_invoice_pdf_to_erp(
    store: TaskDiveMemoryStore,
) -> tuple[SandboxTraceBundle, ClosedLoopRunResult]:
    frame = _make_canvas("PDF Viewer -> Legacy ERP")
    pdf_box = BoundingBox(x=14, y=38, width=130, height=28)
    total_box = BoundingBox(x=14, y=74, width=130, height=28)
    email_box = BoundingBox(x=166, y=38, width=138, height=28)
    submit_box = BoundingBox(x=184, y=176, width=116, height=32)

    _draw_box(frame, pdf_box, (66, 95, 140), "INV-4092 Statement")
    _draw_box(frame, total_box, (52, 76, 112), "$1,240.00 Total")
    _draw_box(frame, email_box, (222, 226, 236))
    _draw_box(frame, submit_box, (55, 82, 190), "Submit Invoice")

    def on_action(kind: str, arg: object) -> None:
        if kind == "write_text":
            _draw_box(frame, email_box, (34, 48, 84), "Entry Typed")
        elif kind == "click" and isinstance(arg, tuple) and arg[1] >= 170:
            _draw_box(frame, submit_box, (38, 128, 72), "Submitted")

    snap = UIATreeSnapshot(
        window=WindowGeometry(
            hwnd=101,
            title="PDF Viewer -> Legacy ERP",
            class_name="TaskDiveERP",
            bounds=BoundingBox(x=0, y=0, width=320, height=240),
        ),
        nodes=[
            UIElementNode(
                element_id="pdf_attach",
                name="Attached Invoice Statement",
                control_type="Document",
                bounds=pdf_box,
                source=GroundSource.UIA_FAST_PATH,
                window_title="PDF Viewer -> Legacy ERP",
            ),
            UIElementNode(
                element_id="erp_vendor_email",
                name="Vendor Email",
                control_type="Edit",
                bounds=email_box,
                source=GroundSource.UIA_FAST_PATH,
                window_title="PDF Viewer -> Legacy ERP",
            ),
            UIElementNode(
                element_id="erp_submit",
                name="Submit Invoice Entry",
                control_type="Button",
                bounds=submit_box,
                source=GroundSource.UIA_FAST_PATH,
                window_title="PDF Viewer -> Legacy ERP",
            ),
        ],
        build_time_ms=4.5,
    )
    steps = [
        {
            "intent": "Read Attached Invoice Statement",
            "action_type": "read",
            "target_element_id": "pdf_attach",
            "sanitized_payload": None,
            "risk_tier": "SAFE_READ",
            "rationale": "Confirm PDF statement identity via UIA",
        },
        {
            "intent": "Invoice Total",
            "action_type": "inspect",
            "target_element_id": None,
            "sanitized_payload": None,
            "risk_tier": "SAFE_READ",
            "rationale": "Ground unlabelled total via cropped Tier-2 VLM ROI",
        },
        {
            "intent": "Type Vendor Email in Legacy ERP",
            "action_type": "type",
            "target_element_id": "erp_vendor_email",
            "sanitized_payload": "vendor@northwind.test",
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Populate vendor email using token vault",
        },
        {
            "intent": "Submit Invoice Entry",
            "action_type": "click",
            "target_element_id": "erp_submit",
            "sanitized_payload": None,
            "risk_tier": "EXTERNAL_COMMIT",
            "rationale": "Pause at HITL Approval Pill before posting ERP entry",
        },
    ]
    ocr_words = [
        OCRWord(
            text="vendor@northwind.test",
            bounds=BoundingBox(x=168, y=42, width=124, height=18),
        ),
        OCRWord(
            text="INV-4092",
            bounds=BoundingBox(x=18, y=42, width=72, height=18),
        ),
    ]
    return _run_closed_loop_trace(
        scenario_id="invoice_pdf_to_erp",
        title="Invoice PDF -> Legacy ERP Entry",
        app_name="PDF Viewer -> Legacy ERP",
        command="Extract INV-4092, enter vendor@northwind.test into ERP, and submit",
        steps_payload=steps,
        vlm_target_box=[44, 308, 450, 425],
        uia_provider=lambda: snap,
        ocr_words=ocr_words,
        frame=frame,
        on_action=on_action,
        store=store,
    )


def _record_spreadsheet_reconciliation(
    store: TaskDiveMemoryStore,
) -> tuple[SandboxTraceBundle, ClosedLoopRunResult]:
    frame = _make_canvas("Spreadsheet -> Ledger")
    row_box = BoundingBox(x=16, y=42, width=180, height=28)
    reconcile_box = BoundingBox(x=24, y=104, width=126, height=32)
    post_box = BoundingBox(x=176, y=176, width=124, height=32)

    _draw_box(frame, row_box, (55, 88, 72), "Row 14 · INV-7712")
    _draw_box(frame, reconcile_box, (74, 88, 128), "Reconcile Row")
    _draw_box(frame, post_box, (55, 82, 190), "Post Reconciliation")

    state = {"modal_dismissed": False}

    def on_action(kind: str, arg: object) -> None:
        if kind == "press_key" and arg == "escape":
            state["modal_dismissed"] = True
        elif kind == "click" and isinstance(arg, tuple):
            if arg[1] >= 170:
                _draw_box(frame, post_box, (38, 128, 72), "Posted")
            elif state["modal_dismissed"]:
                _draw_box(frame, reconcile_box, (42, 118, 96), "Reconciled")

    nodes = [
        UIElementNode(
            element_id="sheet_row_14",
            name="Expense Row INV-7712",
            control_type="DataItem",
            bounds=row_box,
            source=GroundSource.UIA_FAST_PATH,
            window_title="Spreadsheet -> Ledger",
        ),
        UIElementNode(
            element_id="btn_reconcile",
            name="Reconcile Row",
            control_type="Button",
            bounds=reconcile_box,
            source=GroundSource.UIA_FAST_PATH,
            window_title="Spreadsheet -> Ledger",
        ),
        UIElementNode(
            element_id="btn_post_ledger",
            name="Post Reconciliation",
            control_type="Button",
            bounds=post_box,
            source=GroundSource.UIA_FAST_PATH,
            window_title="Spreadsheet -> Ledger",
        ),
    ]

    def uia_provider() -> UIATreeSnapshot:
        win_title = (
            "Session Timeout Popup"
            if not state["modal_dismissed"]
            else "Spreadsheet -> Ledger"
        )
        return UIATreeSnapshot(
            window=WindowGeometry(
                hwnd=202,
                title=win_title,
                class_name="TaskDiveSheet",
                bounds=BoundingBox(x=0, y=0, width=320, height=240),
            ),
            nodes=nodes,
            build_time_ms=3.8,
        )

    steps = [
        {
            "intent": "Read expense row",
            "action_type": "read",
            "target_element_id": "sheet_row_14",
            "sanitized_payload": None,
            "risk_tier": "SAFE_READ",
            "rationale": "Verify expense row before ledger reconciliation",
        },
        {
            "intent": "Click Reconcile Row button",
            "action_type": "click",
            "target_element_id": "btn_reconcile",
            "sanitized_payload": None,
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Heal blocking modal popup and match ledger row",
        },
        {
            "intent": "Post Reconciliation",
            "action_type": "click",
            "target_element_id": "btn_post_ledger",
            "sanitized_payload": None,
            "risk_tier": "EXTERNAL_COMMIT",
            "rationale": "Require HITL confirmation before final ledger post",
        },
    ]
    ocr_words = [
        OCRWord(
            text="INV-7712",
            bounds=BoundingBox(x=68, y=46, width=76, height=18),
        )
    ]
    return _run_closed_loop_trace(
        scenario_id="spreadsheet_reconciliation",
        title="Spreadsheet Reconciliation",
        app_name="Spreadsheet -> Ledger",
        command="Reconcile INV-7712 row and post reconciliation",
        steps_payload=steps,
        vlm_target_box=None,
        uia_provider=uia_provider,
        ocr_words=ocr_words,
        frame=frame,
        on_action=on_action,
        store=store,
    )


def _record_window_tiling_summary_draft(
    store: TaskDiveMemoryStore,
) -> tuple[SandboxTraceBundle, ClosedLoopRunResult]:
    frame = _make_canvas("Workspace -> Notes Draft")
    tile_box = BoundingBox(x=16, y=42, width=132, height=30)
    notes_read_box = BoundingBox(x=168, y=42, width=136, height=58)
    draft_box = BoundingBox(x=16, y=118, width=284, height=84)

    _draw_box(frame, tile_box, (68, 84, 150), "Tile Left / Right")
    _draw_box(frame, notes_read_box, (58, 72, 96), "Q4 Metrics")
    _draw_box(frame, draft_box, (226, 230, 238))

    def on_action(kind: str, _: object) -> None:
        if kind == "click":
            _draw_box(frame, tile_box, (42, 118, 96), "Tiled Active")
        elif kind == "write_text":
            _draw_box(frame, draft_box, (34, 48, 84), "Draft Saved")

    snap = UIATreeSnapshot(
        window=WindowGeometry(
            hwnd=303,
            title="Workspace -> Notes Draft",
            class_name="TaskDiveNotes",
            bounds=BoundingBox(x=0, y=0, width=320, height=240),
        ),
        nodes=[
            UIElementNode(
                element_id="btn_tile_split",
                name="Tile Windows Left/Right",
                control_type="Button",
                bounds=tile_box,
                source=GroundSource.UIA_FAST_PATH,
                window_title="Workspace -> Notes Draft",
            ),
            UIElementNode(
                element_id="pane_q4_notes",
                name="Q4 Notes Summary",
                control_type="Document",
                bounds=notes_read_box,
                source=GroundSource.UIA_FAST_PATH,
                window_title="Workspace -> Notes Draft",
            ),
            UIElementNode(
                element_id="edit_draft",
                name="Summary Draft",
                control_type="Edit",
                bounds=draft_box,
                source=GroundSource.UIA_FAST_PATH,
                window_title="Workspace -> Notes Draft",
            ),
        ],
        build_time_ms=3.2,
    )
    steps = [
        {
            "intent": "Tile active windows side-by-side",
            "action_type": "click",
            "target_element_id": "btn_tile_split",
            "sanitized_payload": None,
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Arrange workspace layout via Tier-1 UIA",
        },
        {
            "intent": "Read Q4 Notes Summary pane",
            "action_type": "read",
            "target_element_id": "pane_q4_notes",
            "sanitized_payload": None,
            "risk_tier": "SAFE_READ",
            "rationale": "Inspect local notes without modifying external state",
        },
        {
            "intent": "Type summary draft into editor",
            "action_type": "type",
            "target_element_id": "edit_draft",
            "sanitized_payload": "Tiled Q4 summary draft ready for review.",
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Write reversible local draft cleanly via Tier-1 UIA",
        },
    ]
    return _run_closed_loop_trace(
        scenario_id="window_tiling_summary_draft",
        title="Window Tiling + Summary Draft",
        app_name="Workspace -> Notes Draft",
        command="Tile windows side-by-side and write a summary draft",
        steps_payload=steps,
        vlm_target_box=None,
        uia_provider=lambda: snap,
        ocr_words=[],
        frame=frame,
        on_action=on_action,
        store=store,
    )


_SCENARIO_RUNNERS: dict[
    str, Callable[[TaskDiveMemoryStore], tuple[SandboxTraceBundle, ClosedLoopRunResult]]
] = {
    "invoice_pdf_to_erp": _record_invoice_pdf_to_erp,
    "spreadsheet_reconciliation": _record_spreadsheet_reconciliation,
    "window_tiling_summary_draft": _record_window_tiling_summary_draft,
}


def record_canonical_trace(
    scenario_id: str,
    store: TaskDiveMemoryStore | None = None,
) -> tuple[SandboxTraceBundle, ClosedLoopRunResult]:
    """Execute and record a canonical multi-app workflow through ClosedLoopRuntime."""
    if scenario_id not in _SCENARIO_RUNNERS:
        raise ValueError(
            f"Unknown scenario '{scenario_id}'. Expected one of {CANONICAL_TRACE_IDS}."
        )
    owned_store = store is None
    eff_store = store or TaskDiveMemoryStore(":memory:")
    try:
        return _SCENARIO_RUNNERS[scenario_id](eff_store)
    finally:
        if owned_store:
            eff_store.close()


def verify_canonical_trace(
    bundle: SandboxTraceBundle,
    *,
    expected_scenario: str | None = None,
) -> TraceVerificationResult:
    """Validate 0 KB Cloud Egress, PII redaction, frame integrity, and trace invariants."""
    errors: list[str] = []

    if not bundle.zero_egress_verified or bundle.roi_telemetry.cloud_egress_kb != 0.0:
        errors.append("Trace failed 0 KB Cloud Egress verification.")

    if len(bundle.steps) < 3:
        errors.append(f"Expected at least 3 trace steps, got {len(bundle.steps)}.")

    for step in bundle.steps:
        if not step.passed:
            errors.append(f"Step {step.step_id} did not pass state verification.")
        raw_png = decode_frame_b64(step.masked_frame_b64)
        if not raw_png or not raw_png.startswith(b"\x89PNG"):
            errors.append(f"Step {step.step_id} missing valid PNG masked frame.")

    serialized = bundle.model_dump_json()
    for secret in _FORBIDDEN_TRACE_SECRETS:
        if secret in serialized:
            errors.append(f"Raw PII string '{secret}' leaked in exported bundle.")

    if _RAW_EMAIL_RE.search(serialized):
        errors.append("Unmasked email address matched in exported trace bundle.")

    scenario = expected_scenario or bundle.bundle_id
    if scenario == "invoice_pdf_to_erp":
        if bundle.roi_telemetry.tier2_vlm_steps < 1:
            errors.append("invoice_pdf_to_erp must include Tier-2 VLM ROI grounding.")
        if not any(s.hitl_checkpoint is not None for s in bundle.steps):
            errors.append("invoice_pdf_to_erp must record an HITL approval checkpoint.")
    elif scenario == "spreadsheet_reconciliation":
        if not bundle.recovery_branches:
            errors.append("spreadsheet_reconciliation must record recovery_branches.")
        if not any(s.hitl_checkpoint is not None for s in bundle.steps):
            errors.append(
                "spreadsheet_reconciliation must record an HITL approval checkpoint."
            )
    elif (
        scenario == "window_tiling_summary_draft"
        and bundle.roi_telemetry.tier1_ratio != 1.0
    ):
        errors.append(
            "window_tiling_summary_draft must maintain tier1_ratio == 1.0."
        )

    return TraceVerificationResult(
        bundle_id=bundle.bundle_id,
        passed=(len(errors) == 0),
        errors=errors,
        step_count=len(bundle.steps),
        tier1_ratio=bundle.roi_telemetry.tier1_ratio,
        cloud_egress_kb=bundle.roi_telemetry.cloud_egress_kb,
    )


def record_all_canonical_traces(
    output_dir: Path | str | None = None,
    store: TaskDiveMemoryStore | None = None,
) -> dict[str, SandboxTraceBundle]:
    """Record, verify, and optionally export all three canonical workflow bundles."""
    owned_store = store is None
    eff_store = store or TaskDiveMemoryStore(":memory:")
    exporter = TraceExporter()
    bundles: dict[str, SandboxTraceBundle] = {}
    try:
        for scenario_id in CANONICAL_TRACE_IDS:
            bundle, run_res = record_canonical_trace(scenario_id, store=eff_store)
            if run_res.final_state != AgentState.COMPLETED:
                raise RuntimeError(
                    f"Canonical trace '{scenario_id}' ended in {run_res.final_state}: "
                    f"{run_res.detail}"
                )
            verif = verify_canonical_trace(bundle, expected_scenario=scenario_id)
            if not verif.passed:
                raise ValueError(
                    f"Trace verification failed for '{scenario_id}': "
                    f"{'; '.join(verif.errors)}"
                )
            if output_dir is not None:
                out_path = Path(output_dir) / f"{scenario_id}.json"
                exporter.export_json(bundle, out_path)
            bundles[scenario_id] = bundle
    finally:
        if owned_store:
            eff_store.close()
    return bundles
