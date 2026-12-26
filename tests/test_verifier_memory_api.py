"""Unit tests for ROI-SSIM verifier, SQLite recovery memory, and FastAPI Studio routes."""

from __future__ import annotations

import numpy as np
import pytest
from fastapi.testclient import TestClient

from taskdive.agents.verifier import StateVerifier, compute_roi_ssim, compute_uia_delta
from taskdive.bus import InMemoryEventBus
from taskdive.memory.store import (
    AuditRunRecord,
    AuditStepRecord,
    TaskDiveMemoryStore,
)
from taskdive.schemas import (
    BlockerClass,
    BoundingBox,
    EventTopic,
    GroundSource,
    PlannedStep,
    RiskTier,
    UIElementNode,
)
from web.app import create_studio_app


def _make_node(
    name: str = "Status",
    value: str = "Pending",
    is_enabled: bool = True,
) -> UIElementNode:
    return UIElementNode(
        element_id="lblStatus",
        name=name,
        control_type="TextControl",
        bounds=BoundingBox(x=40, y=40, width=80, height=40),
        source=GroundSource.UIA_FAST_PATH,
        properties={"value": value, "is_enabled": is_enabled},
    )


def test_roi_ssim_is_immune_to_background_clock_or_caret_noise() -> None:
    before = np.full((200, 240, 3), 240, dtype=np.uint8)
    after = before.copy()
    # Simulate taskbar clock / cursor noise outside the target ROI
    after[180:198, 200:238] = (10, 20, 30)

    roi = BoundingBox(x=40, y=40, width=80, height=40)
    assert compute_roi_ssim(before, after, roi) == pytest.approx(1.0)

    # Now mutate inside the target ROI
    after[45:75, 45:115] = (30, 60, 180)
    assert compute_roi_ssim(before, after, roi) < 0.9


def test_state_verifier_detects_uia_delta_and_emits_events() -> None:
    bus = InMemoryEventBus()
    verifier = StateVerifier(bus=bus)

    before_img = np.full((150, 200, 3), 220, dtype=np.uint8)
    after_img = before_img.copy()
    after_img[45:75, 45:115] = (40, 90, 200)

    before_node = _make_node(value="Pending")
    after_node = _make_node(value="Saved")
    step = PlannedStep(
        step_id="step-v1",
        intent="Click Save",
        action_type="click",
        target=before_node,
        risk_tier=RiskTier.REVERSIBLE_UI,
    )

    delta = compute_uia_delta(
        before_node,
        after_node,
        before_focus_id="btnSave",
        after_focus_id="lblStatus",
    )
    assert "Value" in delta
    assert "focus" in delta

    outcome = verifier.verify_step(
        step,
        before_img,
        after_img,
        before_node=before_node,
        after_node=after_node,
        run_id="run-ver",
    )
    assert outcome.passed is True
    assert outcome.roi_ssim < 0.985
    assert "Value" in outcome.uia_delta
    assert len(bus.history(topic=EventTopic.STATE_VERIFIED, run_id="run-ver")) == 1

    # Unchanged ROI and unchanged UIA triggers BLOCKER_DETECTED
    unchanged = verifier.verify_step(
        step,
        before_img,
        before_img,
        before_node=before_node,
        after_node=before_node,
        run_id="run-ver",
    )
    assert unchanged.passed is False
    assert unchanged.blocker == BlockerClass.SPINNER_WAIT
    assert len(bus.history(topic=EventTopic.BLOCKER_DETECTED, run_id="run-ver")) == 1


def test_sqlite_memory_store_audit_and_episodic_recovery_hits(tmp_path) -> None:
    db_file = tmp_path / "taskdive.sqlite3"
    store = TaskDiveMemoryStore(db_file)
    try:
        store.record_run(
            AuditRunRecord(
                run_id="run-1",
                command="Submit invoice",
                window_title="Legacy ERP",
                status="COMPLETED",
                cloud_egress_kb=0.0,
            )
        )
        store.record_step(
            AuditStepRecord(
                run_id="run-1",
                step_id="s1",
                intent="Click Submit",
                action_type="click",
                risk_tier="EXTERNAL_COMMIT",
                ground_source="UIA_FAST_PATH",
                roi_ssim=0.81,
                passed=True,
                latency_ms=14.2,
            )
        )

        run, steps = store.get_run_detail("run-1")
        assert run is not None
        assert run.status == "COMPLETED"
        assert len(steps) == 1
        assert steps[0].roi_ssim == pytest.approx(0.81)

        store.cache_recovery_plan(
            "legacy_erp.exe::Billing",
            BlockerClass.MODAL_POPUP,
            [{"action": "press_key", "payload": "Escape"}],
        )
        hit1 = store.lookup_recovery_plan(
            "legacy_erp.exe::Billing", BlockerClass.MODAL_POPUP
        )
        hit2 = store.lookup_recovery_plan(
            "legacy_erp.exe::Billing", BlockerClass.MODAL_POPUP
        )
        assert hit1 is not None and hit2 is not None
        assert hit2.hit_count == 2
        assert hit2.recovery_plan[0]["payload"] == "Escape"

        summary = store.telemetry_summary()
        assert summary["total_runs"] == 1
        assert summary["total_egress_kb"] == 0.0
        assert summary["tier1_steps"] == 1
        assert summary["cached_recovery_plans"] == 1
        assert summary["recovery_hits"] == 2
    finally:
        store.close()


def test_fastapi_studio_routes_and_telemetry_apis(tmp_path) -> None:
    store = TaskDiveMemoryStore(tmp_path / "studio.sqlite3")
    bus = InMemoryEventBus()
    app = create_studio_app(inspectors=True, memory_store=store, bus=bus)
    client = TestClient(app)

    try:
        health = client.get("/api/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok", "zero_egress_kb": 0}

        created = client.post(
            "/api/runs",
            json={
                "run_id": "run-api-1",
                "command": "Reconcile expenses.xlsx",
                "window_title": "Excel",
                "status": "COMPLETED",
            },
        )
        assert created.status_code == 201
        assert created.json()["run"]["run_id"] == "run-api-1"

        assert client.get("/api/runs").json()["count"] == 1
        assert client.get("/api/runs/run-api-1").status_code == 200
        assert client.get("/api/runs/missing").status_code == 404
        assert client.get("/api/telemetry").json()["total_runs"] == 1
        assert client.get("/api/recovery").json()["count"] == 0

        wf = client.get("/workflows")
        assert wf.status_code == 200
        assert "Content-Security-Policy" in wf.headers

        audit = client.get("/audit")
        assert audit.status_code == 200
    finally:
        store.close()


def test_state_verifier_detects_short_text_typing_in_large_roi() -> None:
    before = np.full((600, 800, 3), 245, dtype=np.uint8)
    after = before.copy()
    # Small typed word inside a large full-screen editor box (barely changes global SSIM).
    after[120:136, 100:145] = (20, 20, 20)

    node = UIElementNode(
        element_id="focused_window",
        name="Focused Window",
        control_type="Window",
        bounds=BoundingBox(x=0, y=0, width=800, height=600),
        source=GroundSource.UIA_FAST_PATH,
    )
    step = PlannedStep(
        step_id="step-type-large",
        intent="Type hello",
        action_type="type",
        target=node,
        sanitized_payload="hello",
        risk_tier=RiskTier.REVERSIBLE_UI,
    )
    verif = StateVerifier(ssim_change_threshold=0.985).verify_step(step, before, after)
    assert verif.passed is True
