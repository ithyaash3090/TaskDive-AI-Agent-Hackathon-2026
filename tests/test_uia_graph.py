"""Unit and mock-tree tests for Tier-1 UIA resolution, relative-offset invariance & SLOs."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from taskdive.config import TaskDiveConfig
from taskdive.agents.planner import PlannerAgent, PlannerError
from taskdive.agents.runtime import _current_control
from taskdive.graph.prompts import build_planning_prompt
from taskdive.enclave import PIIEnclave
from taskdive.graph.uia_tree import (
    UIATreeBuilder,
    WindowGeometry,
    compute_relative_offset,
    resolve_bounds_from_relative_offset,
)
from taskdive.schemas import BoundingBox, GroundSource


@dataclass
class _MockControl:
    Name: str
    ControlTypeName: str
    AutomationId: str
    BoundingRectangle: tuple[int, int, int, int]
    IsEnabled: bool = True
    Value: str | None = None
    children: list[_MockControl] = field(default_factory=list)

    def GetChildren(self) -> list[_MockControl]:
        return self.children


def _sample_window_and_tree() -> tuple[WindowGeometry, _MockControl]:
    win = WindowGeometry(
        hwnd=1001,
        title="Legacy ERP - Billing",
        class_name="ERPWnd",
        bounds=BoundingBox(x=100, y=50, width=1000, height=700),
        dpi_scale=1.25,
        is_active=True,
    )
    root = _MockControl(
        Name="Legacy ERP - Billing",
        ControlTypeName="WindowControl",
        AutomationId="MainWindow",
        BoundingRectangle=(100, 50, 1100, 750),
        children=[
            _MockControl(
                Name="Vendor Email",
                ControlTypeName="EditControl",
                AutomationId="txtVendorEmail",
                BoundingRectangle=(180, 180, 480, 212),
                Value="[EMAIL_1]",
            ),
            _MockControl(
                Name="Submit Invoice",
                ControlTypeName="ButtonControl",
                AutomationId="btnSubmit",
                BoundingRectangle=(850, 660, 990, 700),
            ),
            _MockControl(
                Name="",
                ControlTypeName="PaneControl",
                AutomationId="",
                BoundingRectangle=(180, 260, 880, 620),
            ),
        ],
    )
    return win, root


def test_uia_tree_builder_walks_mock_tree_within_latency_budget() -> None:
    budget = TaskDiveConfig.load_budget()
    builder = UIATreeBuilder(root_provider=lambda _hwnd: _sample_window_and_tree())
    snapshot = builder.build_snapshot()

    assert snapshot.window.title == "Legacy ERP - Billing"
    assert snapshot.control_count == 4
    assert snapshot.build_time_ms <= budget.tier1_uia_max_ms
    assert all(n.source == GroundSource.UIA_FAST_PATH for n in snapshot.nodes)


def test_panel_context_survives_deep_trees_duplicate_ids_and_prompt_limit():
    win, root = _sample_window_and_tree()
    rect = (120, 140, 250, 200)
    root.children = [_MockControl(f"Item {i}", "ButtonControl", str(i), rect) for i in range(40)]
    for panel in ("Personal", "Business"):
        button = _MockControl("Apply", "ButtonControl", "apply", rect)
        branch = _MockControl(panel, "PaneControl", "", rect, children=[button])
        for _ in range(10):
            branch = _MockControl("", "GroupControl", "", rect, children=[branch])
        root.children.append(branch)
    hidden = _MockControl("Private", "EditControl", "", rect)
    hidden.IsPassword = True
    root.children.append(hidden)
    builder = UIATreeBuilder(root_provider=lambda _: (win, root))
    snap = builder.build_snapshot()
    assert all(n.name != "Private" for n in snap.nodes)
    buttons = [n for n in snap.nodes if n.name == "Apply"]
    assert len({n.element_id for n in buttons}) == 2
    prompt = build_planning_prompt("Click Apply in Business panel", snap.nodes)
    assert prompt.user_prompt.index("'panel': 'Business'") < prompt.user_prompt.index("'panel': 'Personal'")
    with pytest.raises(PlannerError, match="Multiple"):
        PlannerAgent._resolve_target("Apply", buttons)
    target = buttons[1]
    assert PlannerAgent._resolve_target(target.element_id, snap.nodes) == target
    enclave = PIIEnclave()
    assert _current_control(snap, target, enclave) is not None
    moved = target.model_copy(deep=True, update={"bounds": target.bounds.model_copy(update={"x": 301})})
    snap.nodes = [moved]
    assert _current_control(snap, target, enclave).bounds.x == 301
    moved.properties["panel"] = "Different"
    assert _current_control(snap, target, enclave) is None


def test_uia_find_controls_exact_partial_and_type_filter() -> None:
    builder = UIATreeBuilder(root_provider=lambda _hwnd: _sample_window_and_tree())
    snapshot = builder.build_snapshot()

    exact = builder.find_controls(snapshot, "Submit Invoice", control_type="Button")
    assert len(exact) == 1
    assert exact[0].element_id == "btnSubmit"
    assert exact[0].confidence == 1.0

    by_aid = builder.find_controls(snapshot, "txtVendorEmail")
    assert len(by_aid) == 1
    assert by_aid[0].name == "Vendor Email"

    # Filtered out when control_type doesn't match
    assert builder.find_controls(snapshot, "Submit Invoice", control_type="Edit") == []


def test_uia_tree_builder_respects_max_nodes_and_depth() -> None:
    deep_leaf = _MockControl("Deep Leaf", "ButtonControl", "leaf", (120, 120, 200, 150))
    mid = _MockControl(
        "Mid", "PaneControl", "mid", (110, 110, 300, 300), children=[deep_leaf]
    )
    root = _MockControl(
        "Root", "WindowControl", "root", (100, 100, 500, 500), children=[mid]
    )
    win = WindowGeometry(
        hwnd=1,
        title="Root",
        class_name="Wnd",
        bounds=BoundingBox(x=100, y=100, width=400, height=400),
    )

    shallow = UIATreeBuilder(
        root_provider=lambda _: (win, root), max_depth=1
    ).build_snapshot()
    assert [n.element_id for n in shallow.nodes] == ["root", "mid"]

    capped = UIATreeBuilder(
        root_provider=lambda _: (win, root), max_nodes=1
    ).build_snapshot()
    assert capped.control_count == 1


def test_relative_offset_anchor_invariant_across_move_resize_and_dpi() -> None:
    win_a = BoundingBox(x=100, y=50, width=1000, height=700)
    ctrl_a = BoundingBox(x=850, y=660, width=140, height=40)
    rel = compute_relative_offset(ctrl_a, win_a)

    # Window moved and resized (e.g., 1.5x DPI / layout shift)
    win_b = BoundingBox(x=320, y=140, width=1500, height=1050)
    ctrl_b = BoundingBox(
        x=320 + int(round((850 - 100) * 1.5)),
        y=140 + int(round((660 - 50) * 1.5)),
        width=int(round(140 * 1.5)),
        height=int(round(40 * 1.5)),
    )
    rel_b = compute_relative_offset(ctrl_b, win_b)

    assert rel_b[0] == pytest.approx(rel[0], abs=1e-3)
    assert rel_b[1] == pytest.approx(rel[1], abs=1e-3)

    reconstructed = resolve_bounds_from_relative_offset(
        rel, win_b, width=210, height=60
    )
    assert reconstructed.center[0] == pytest.approx(ctrl_b.center[0], abs=2)
    assert reconstructed.center[1] == pytest.approx(ctrl_b.center[1], abs=2)
