"""Unit tests for package structure, configuration, schemas, and event bus."""

from __future__ import annotations

import importlib
from pathlib import Path

import pytest
from pydantic import ValidationError

from taskdive import (
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    GroundSource,
    InMemoryEventBus,
    PlannedStep,
    RiskTier,
    TaskDiveConfig,
    UIElementNode,
    VLMConfig,
)


def test_package_layout_imports_cleanly() -> None:
    modules = [
        "taskdive",
        "taskdive.enclave",
        "taskdive.graph",
        "taskdive.agents",
        "taskdive.guard",
        "taskdive.memory",
        "taskdive.hud",
        "taskdive.sandbox",
        "web",
        "tests",
    ]
    for mod in modules:
        assert importlib.import_module(mod) is not None


def test_vlm_config_enforces_loopback_hosts() -> None:
    assert VLMConfig(host="127.0.0.1", port=8080).base_url == "http://127.0.0.1:8080"
    assert VLMConfig(host="localhost", port=9000).base_url == "http://localhost:9000"
    assert VLMConfig(host="::1", port=8080).base_url == "http://[::1]:8080"

    for remote in ("api.example.com", "8.8.8.8", "0.0.0.0"):
        with pytest.raises(ValidationError):
            VLMConfig(host=remote)


def test_load_budget_slos_matches_repo_budget() -> None:
    slos = TaskDiveConfig.load_budget(Path("budget.json"))
    assert slos.max_cloud_egress_kb == 0
    assert 0 < slos.tier1_uia_max_ms <= 50
    assert 0 < slos.tier2_vlm_crop_max_ms <= 5000
    assert 64 <= slos.max_roi_crop_px <= 1280


def test_planned_step_readiness_requires_risk_and_target() -> None:
    missing_risk = PlannedStep(intent="Click Submit", action_type="click")
    assert missing_risk.readiness_error() is not None

    missing_target = PlannedStep(
        intent="Click Submit",
        action_type="click",
        risk_tier=RiskTier.EXTERNAL_COMMIT,
    )
    assert missing_target.readiness_error() is not None

    node = UIElementNode(
        element_id="btn_submit",
        name="Submit",
        control_type="Button",
        bounds=BoundingBox(x=100, y=200, width=120, height=40),
        source=GroundSource.UIA_FAST_PATH,
    )
    ready = PlannedStep(
        intent="Click Submit",
        action_type="click",
        target=node,
        risk_tier=RiskTier.EXTERNAL_COMMIT,
    )
    assert ready.readiness_error() is None
    assert node.bounds.center == (160, 220)
    assert node.bounds.area == 4800


def test_in_memory_event_bus_routes_and_filters_history() -> None:
    bus = InMemoryEventBus(max_history=10)
    grounded_events: list[ExecutionEvent] = []
    all_events: list[ExecutionEvent] = []

    unsub_grounded = bus.subscribe(EventTopic.TARGET_GROUNDED, grounded_events.append)
    bus.subscribe("*", all_events.append)

    ev1 = ExecutionEvent(
        topic=EventTopic.COMMAND_SUBMITTED,
        run_id="run-1",
        source_agent="hud",
        payload={"command": "Submit invoice"},
    )
    ev2 = ExecutionEvent(
        topic=EventTopic.TARGET_GROUNDED,
        run_id="run-1",
        source_agent="graph",
        payload={"element_id": "btn_submit"},
    )
    ev3 = ExecutionEvent(
        topic=EventTopic.TARGET_GROUNDED,
        run_id="run-2",
        source_agent="graph",
        payload={"element_id": "btn_save"},
    )

    assert bus.publish(ev1) == 1
    assert bus.publish(ev2) == 2
    unsub_grounded()
    assert bus.publish(ev3) == 1

    assert [e.event_id for e in grounded_events] == [ev2.event_id]
    assert len(all_events) == 3
    assert len(bus.history(topic=EventTopic.TARGET_GROUNDED)) == 2
    assert len(bus.history(run_id="run-1")) == 2
    assert [e.event_id for e in bus.history(limit=2)] == [ev2.event_id, ev3.event_id]

    bus.clear()
    assert bus.history() == []
