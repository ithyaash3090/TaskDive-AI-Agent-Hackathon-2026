"""End-to-end integration, benchmark threshold, and deployment smoke tests."""

from __future__ import annotations

import numpy as np
from fastapi.testclient import TestClient

from taskdive.agents.executor import OSKinematicsExecutor
from taskdive.agents.verifier import StateVerifier
from taskdive.bus import InMemoryEventBus
from taskdive.config import TaskDiveConfig
from taskdive.enclave.enclave import OCRWord, PIIEnclave
from taskdive.graph.hybrid_router import HybridGroundingRouter
from taskdive.graph.uia_tree import UIATreeBuilder, WindowGeometry
from taskdive.guard.egress import ZeroEgressMonitor
from taskdive.memory.store import AuditRunRecord, AuditStepRecord, TaskDiveMemoryStore
from taskdive.sandbox.exporter import TraceExporter
from taskdive.schemas import (
    ApprovalDecision,
    BoundingBox,
    GroundSource,
    PlannedStep,
    RiskTier,
)
from tests.test_guard_and_executor import _StubOSBackend
from tests.test_uia_graph import _MockControl
from web.app import create_studio_app


def test_e2e_local_pipeline_to_sandbox_replay_and_benchmarks(tmp_path) -> None:
    budget = TaskDiveConfig.load_budget()
    bus = InMemoryEventBus()
    enclave = PIIEnclave(
        ocr_fn=lambda _img: [
            OCRWord(
                text="vendor@acme.test",
                bounds=BoundingBox(x=10, y=10, width=140, height=24),
                confidence=0.99,
            )
        ],
        bus=bus,
    )

    before_raw = np.full((300, 500, 3), 235, dtype=np.uint8)
    masked_frame, masked_meta = enclave.process_frame(before_raw, run_id="run-e2e")
    assert masked_meta.spans[0].token == "[EMAIL_1]"

    win = WindowGeometry(
        hwnd=77,
        title="Legacy ERP - Billing",
        class_name="ERPWnd",
        bounds=BoundingBox(x=0, y=0, width=500, height=300),
        is_active=True,
    )
    root = _MockControl(
        Name="Legacy ERP - Billing",
        ControlTypeName="WindowControl",
        AutomationId="winBilling",
        BoundingRectangle=(0, 0, 500, 300),
        children=[
            _MockControl(
                Name="Vendor Email",
                ControlTypeName="EditControl",
                AutomationId="txtEmail",
                BoundingRectangle=(40, 80, 260, 112),
            ),
            _MockControl(
                Name="Submit Invoice",
                ControlTypeName="ButtonControl",
                AutomationId="btnSubmit",
                BoundingRectangle=(320, 220, 460, 260),
            ),
        ],
    )
    snapshot = UIATreeBuilder(root_provider=lambda _h: (win, root)).build_snapshot()
    router = HybridGroundingRouter(
        vlm_grounder=lambda *_: {
            "found": True,
            "label": "Ledger Cell",
            "control_type": "CustomCell",
            "bbox_1000": [100, 200, 300, 320],
            "grid_cell": "B2",
            "confidence": 0.9,
        },
        bus=bus,
        max_roi_crop_px=budget.max_roi_crop_px,
    )

    # 1. Tier-1 UIA grounding + keystroke-time token re-hydration
    g_email = router.ground("Vendor Email", snapshot, masked_frame, run_id="run-e2e")
    g_submit = router.ground("Submit Invoice", snapshot, masked_frame, run_id="run-e2e")
    g_canvas = router.ground("Ledger Cell", snapshot, masked_frame, run_id="run-e2e")
    assert (
        g_email.target is not None and g_email.tier_used == GroundSource.UIA_FAST_PATH
    )
    assert (
        g_submit.target is not None and g_submit.tier_used == GroundSource.UIA_FAST_PATH
    )
    assert (
        g_canvas.target is not None and g_canvas.tier_used == GroundSource.VLM_ROI_CROP
    )

    backend = _StubOSBackend()
    executor = OSKinematicsExecutor(vault=enclave.vault, backend=backend, bus=bus)
    verifier = StateVerifier(bus=bus)
    store = TaskDiveMemoryStore(tmp_path / "e2e.sqlite3")
    monitor = ZeroEgressMonitor(bus=bus)

    try:
        with monitor.session(run_id="run-e2e"):
            step1 = PlannedStep(
                step_id="s1",
                intent="Type vendor email",
                action_type="type",
                target=g_email.target,
                sanitized_payload="[EMAIL_1]",
                risk_tier=RiskTier.REVERSIBLE_UI,
            )
            exec1 = executor.execute_step(step1, run_id="run-e2e")
            assert exec1.executed is True
            assert ("write_text", "vendor@acme.test") in backend.events

            after_email = masked_frame.copy()
            after_email[85:108, 45:255] = (30, 80, 160)
            ver1 = verifier.verify_step(
                step1, masked_frame, after_email, run_id="run-e2e"
            )
            assert ver1.passed is True

            step2 = PlannedStep(
                step_id="s2",
                intent="Submit invoice",
                action_type="click",
                target=g_submit.target,
                risk_tier=RiskTier.EXTERNAL_COMMIT,
            )
            exec2 = executor.execute_step(
                step2,
                approval_handler=lambda s: ApprovalDecision(
                    step_id=s.step_id, approved=True
                ),
                run_id="run-e2e",
            )
            assert exec2.executed is True
            after_submit = after_email.copy()
            after_submit[225:255, 325:455] = (20, 140, 80)
            ver2 = verifier.verify_step(
                step2, after_email, after_submit, run_id="run-e2e"
            )
            assert ver2.passed is True

        egress_report = monitor.report()
        assert egress_report.cloud_egress_kb == budget.max_cloud_egress_kb
        assert egress_report.zero_egress_verified is True

        store.record_run(
            AuditRunRecord(
                run_id="run-e2e",
                command="Enter vendor email and submit invoice",
                window_title=win.title,
                status="COMPLETED",
                cloud_egress_kb=egress_report.cloud_egress_kb,
            )
        )
        store.record_step(
            AuditStepRecord(
                run_id="run-e2e",
                step_id="s1",
                intent=step1.intent,
                action_type=step1.action_type,
                risk_tier=RiskTier.REVERSIBLE_UI.value,
                ground_source=g_email.tier_used.value,
                roi_ssim=ver1.roi_ssim,
                passed=ver1.passed,
                latency_ms=g_email.elapsed_ms + exec1.elapsed_ms,
                detail={"sanitized_payload": "[EMAIL_1]"},
            )
        )
        store.record_step(
            AuditStepRecord(
                run_id="run-e2e",
                step_id="s2",
                intent=step2.intent,
                action_type=step2.action_type,
                risk_tier=RiskTier.EXTERNAL_COMMIT.value,
                ground_source=g_submit.tier_used.value,
                roi_ssim=ver2.roi_ssim,
                passed=ver2.passed,
                latency_ms=g_submit.elapsed_ms + exec2.elapsed_ms,
                detail={"hitl_checkpoint": {"approved": True}},
            )
        )

        exporter = TraceExporter()
        bundle = exporter.export_from_memory(
            store,
            "run-e2e",
            bundle_id="bundle-e2e",
            masked_frames={"s1": after_email, "s2": after_submit},
        )
        assert "vendor@acme.test" not in bundle.model_dump_json()
        assert bundle.roi_telemetry.cloud_egress_kb == 0.0
        assert bundle.roi_telemetry.tier1_ratio >= 0.5
        assert g_email.elapsed_ms <= budget.tier1_uia_max_ms
        assert g_submit.elapsed_ms <= budget.tier1_uia_max_ms

        traces_dir = tmp_path / "traces"
        exporter.export_json(bundle, traces_dir / "bundle-e2e.json")

        # Deployment smoke check on FastAPI Studio & /sandbox endpoints
        app = create_studio_app(inspectors=True, memory_store=store, bus=bus, traces_dir=traces_dir)
        client = TestClient(app)
        assert client.get("/api/health").json() == {"status": "ok", "zero_egress_kb": 0}
        assert client.get("/workflows").status_code == 200
        assert client.get("/audit").status_code == 200
        assert client.get("/sandbox").status_code == 200
        assert client.get("/api/sandbox/traces").json()["count"] == 1
        assert client.get("/api/sandbox/traces/bundle-e2e").status_code == 200
        frame_resp = client.get("/api/sandbox/traces/bundle-e2e/steps/1/frame")
        assert frame_resp.status_code == 200
        assert frame_resp.headers["content-type"] == "image/png"
    finally:
        store.close()
