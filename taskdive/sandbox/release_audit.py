"""Release-wide 0 KB Cloud Egress, HITL safety, SLO budget, and Studio validation."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient
from pydantic import BaseModel, Field, ValidationError

from taskdive import (
    BoundingBox,
    GroundSource,
    InMemoryEventBus,
    PlannedStep,
    RiskTier,
    TaskDiveConfig,
    UIElementNode,
    VLMConfig,
)
from taskdive.config import VLM_TUNING_PRESETS
from taskdive.enclave import PIIEnclave
from taskdive.guard import PolicyGate, ZeroEgressMonitor, ZeroEgressViolationError
from taskdive.memory.store import TaskDiveMemoryStore
from taskdive.sandbox.canonical_traces import (
    CANONICAL_TRACE_IDS,
    DEFAULT_TRACES_DIR,
    verify_canonical_trace,
)
from taskdive.sandbox.exporter import TraceExporter
from taskdive.schemas import ApprovalDecision


class ReleaseAuditReport(BaseModel):
    """Aggregate pass/fail release readiness report across TaskDive invariants."""

    passed: bool
    checks_run: list[str] = Field(default_factory=list)
    failures: list[str] = Field(default_factory=list)
    canonical_traces_verified: int = Field(default=0, ge=0)
    cloud_egress_kb: float = Field(default=0.0, ge=0.0, le=0.0)


def _check_loopback_and_budgets(failures: list[str]) -> None:
    budget = TaskDiveConfig.load_budget()
    if budget.max_cloud_egress_kb != 0:
        failures.append("budget.json max_cloud_egress_kb must equal 0.")

    for preset_name in VLM_TUNING_PRESETS:
        cfg = VLMConfig.for_preset(preset_name)
        if cfg.max_roi_crop_px > budget.max_roi_crop_px:
            failures.append(
                f"Preset '{preset_name}' max_roi_crop_px={cfg.max_roi_crop_px} "
                f"exceeds budget={budget.max_roi_crop_px}."
            )

    try:
        VLMConfig(host="api.example.com")
    except ValidationError:
        pass
    else:
        failures.append("VLMConfig failed to reject non-loopback host.")


def _check_zero_egress_enforcement(failures: list[str]) -> None:
    monitor = ZeroEgressMonitor()
    with monitor.session(run_id="release-egress-check"):
        monitor.inspect_destination("127.0.0.1", 8080)
        try:
            monitor.inspect_destination("203.0.113.10", 443, bytes_attempted=256)
        except ZeroEgressViolationError:
            pass
        else:
            failures.append("ZeroEgressMonitor failed to block external host.")

    rep = monitor.report()
    if rep.cloud_egress_kb != 0.0 or rep.blocked_attempts < 1:
        failures.append("ZeroEgressMonitor did not record blocked external egress.")


def _check_privacy_and_hitl_safety(failures: list[str]) -> None:
    enclave = PIIEnclave()
    masked = enclave.sanitize_text("Send receipt to alice@corp.example")
    if "alice@corp.example" in masked or "[EMAIL_" not in masked:
        failures.append("PIIEnclave failed to tokenize raw email address.")

    node = UIElementNode(
        element_id="btn_send",
        name="Send Wire",
        control_type="Button",
        bounds=BoundingBox(x=10, y=10, width=80, height=30),
        source=GroundSource.UIA_FAST_PATH,
    )
    risky_step = PlannedStep(
        step_id="rel-hitl-1",
        intent="Send Wire Transfer",
        action_type="click",
        target=node,
        sanitized_payload="[EMAIL_1]",
        risk_tier=RiskTier.REVERSIBLE_UI,
    )
    gate = PolicyGate()
    decision = gate.evaluate(risky_step)
    if not decision.requires_approval or decision.risk_tier != RiskTier.EXTERNAL_COMMIT:
        failures.append("PolicyGate failed to escalate Send keyword to EXTERNAL_COMMIT.")

    raw_step = PlannedStep(
        step_id="rel-pii-1",
        intent="Send email",
        action_type="type",
        target=node,
        sanitized_payload="alice@corp.example",
        risk_tier=RiskTier.EXTERNAL_COMMIT,
    )
    if gate.evaluate(raw_step).allowed:
        failures.append("PolicyGate allowed raw unmasked email in payload.")

    aborted = ApprovalDecision(step_id="rel-hitl-1", approved=False)
    if aborted.approved:
        failures.append("Aborted ApprovalDecision reported approved=True.")


def _check_traces_and_studio(
    failures: list[str], traces_dir: Path
) -> int:
    verified = 0
    exporter = TraceExporter()
    for scenario_id in CANONICAL_TRACE_IDS:
        path = traces_dir / f"{scenario_id}.json"
        if not path.is_file():
            failures.append(f"Missing canonical trace JSON: {path}")
            continue
        bundle = exporter.load_bundle(path)
        res = verify_canonical_trace(bundle, expected_scenario=scenario_id)
        if not res.passed:
            failures.append(f"{scenario_id}: {'; '.join(res.errors)}")
        else:
            verified += 1

    from web.app import create_studio_app

    store = TaskDiveMemoryStore(":memory:")
    bus = InMemoryEventBus()
    try:
        app = create_studio_app(memory_store=store, bus=bus, traces_dir=traces_dir, inspectors=True)
        client = TestClient(app)
        if client.get("/api/health").json() != {"status": "ok", "zero_egress_kb": 0}:
            failures.append("Studio /api/health returned unexpected payload.")
        traces_resp = client.get("/api/sandbox/traces")
        if traces_resp.status_code != 200 or traces_resp.json()["count"] < 3:
            failures.append("Studio /api/sandbox/traces missing canonical bundles.")
        for route in ("/workflows", "/api/workflows", "/audit", "/sandbox"):
            resp = client.get(route)
            if resp.status_code != 200 or "Content-Security-Policy" not in resp.headers:
                failures.append(f"Studio route '{route}' failed smoke/CSP check.")
    finally:
        store.close()
    return verified


def run_release_audit(
    traces_dir: Path | str = DEFAULT_TRACES_DIR,
) -> ReleaseAuditReport:
    """Execute final TaskDive release invariant verification across all modules."""
    checks = [
        "loopback_and_budget_slos",
        "zero_egress_socket_enforcement",
        "privacy_enclave_and_hitl_gates",
        "canonical_traces_and_studio_smoke",
    ]
    failures: list[str] = []
    _check_loopback_and_budgets(failures)
    _check_zero_egress_enforcement(failures)
    _check_privacy_and_hitl_safety(failures)
    verified_count = _check_traces_and_studio(failures, Path(traces_dir))
    return ReleaseAuditReport(
        passed=(len(failures) == 0),
        checks_run=checks,
        failures=failures,
        canonical_traces_verified=verified_count,
        cloud_egress_kb=0.0,
    )
