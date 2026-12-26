"""Tests for safe desktop app launching and focused-window execution."""

from __future__ import annotations

import json

from pathlib import Path

import httpx
import numpy as np
import pytest

from taskdive import (
    BoundingBox,
    InMemoryEventBus,
    PlannedStep,
    RiskTier,
    UIElementNode,
    VLMConfig,
)
from taskdive.agents import (
    AppLaunchError,
    DesktopAppResolver,
    OSKinematicsExecutor,
    PlannerAgent,
    classify_step_risk,
    close_desktop_app,
    is_safe_app_launch_target,
)
from taskdive.enclave import PIIEnclave
from taskdive.graph import LlamaServerClient
from taskdive.guard import PolicyGate
from taskdive.schemas import ApprovalDecision, GroundSource


class _LaunchSpyBackend:
    def __init__(self) -> None:
        self.calls: list[tuple[str, object]] = []

    def move_to(self, x: int, y: int, duration: float = 0.12) -> None:
        self.calls.append(("move_to", (x, y)))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.calls.append(("click", (x, y)))

    def write_text(self, text: str, interval: float = 0.01) -> None:
        self.calls.append(("write_text", text))

    def press_key(self, key: str) -> None:
        self.calls.append(("press_key", key))

    def hotkey(self, *keys: str) -> None:
        self.calls.append(("hotkey", keys))

    def scroll(
        self, clicks: int, x: int | None = None, y: int | None = None
    ) -> None:
        self.calls.append(("scroll", clicks))

    def launch_app(self, app_name: str) -> None:
        self.calls.append(("launch_app", app_name))


def test_launch_risk_classification_and_policy_floor() -> None:
    assert (
        classify_step_risk(
            "launch", "Open Notepad", model_risk="REVERSIBLE_UI", payload="notepad"
        )
        == RiskTier.REVERSIBLE_UI
    )
    assert (
        classify_step_risk(
            "launch", "Run shell", model_risk="REVERSIBLE_UI", payload="powershell"
        )
        == RiskTier.EXTERNAL_COMMIT
    )

    gate = PolicyGate()
    target = UIElementNode(
        element_id="active_screen",
        name="Active Screen",
        control_type="Window",
        bounds=BoundingBox(x=0, y=0, width=800, height=600),
        source=GroundSource.UIA_FAST_PATH,
    )
    safe_step = PlannedStep(
        step_id="s-note",
        intent="Open Notepad",
        action_type="launch",
        target=target,
        sanitized_payload="notepad",
        risk_tier=RiskTier.REVERSIBLE_UI,
    )
    unsafe_step = PlannedStep(
        step_id="s-ps",
        intent="Launch powershell",
        action_type="launch",
        target=target,
        sanitized_payload="powershell -Command ls",
        risk_tier=RiskTier.REVERSIBLE_UI,
    )
    assert gate.evaluate(safe_step).requires_approval is False
    assert gate.evaluate(unsafe_step).requires_approval is True


def test_planner_resolves_virtual_screen_and_executor_skips_click_on_focused() -> None:
    steps = [
        {
            "intent": "Open Notepad",
            "action_type": "launch",
            "target_element_id": "active_screen",
            "sanitized_payload": "notepad",
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Launch notepad application",
        },
        {
            "intent": "Type greeting into Notepad",
            "action_type": "type",
            "target_element_id": "focused_window",
            "sanitized_payload": "hello world",
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Write into focused editor",
        },
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"steps": steps})}}]}
        )

    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    enclave = PIIEnclave(ocr_fn=lambda _: [])
    frame = np.full((300, 400, 3), 240, dtype=np.uint8)

    with client, PlannerAgent(client=client, enclave=enclave) as planner:
        plan = planner.compile_plan(
            command="open notepad and type hello world",
            elements=[],
            window_title="Desktop",
            masked_frame=frame,
        )

    assert len(plan.steps) == 2
    assert plan.steps[0].target is not None
    assert plan.steps[0].target.element_id == "active_screen"
    assert plan.steps[1].target is not None
    assert plan.steps[1].target.element_id == "focused_window"

    backend = _LaunchSpyBackend()
    executor = OSKinematicsExecutor(
        vault=enclave.vault, policy_gate=PolicyGate(), backend=backend, bus=InMemoryEventBus()
    )
    out1 = executor.execute_step(plan.steps[0])
    out2 = executor.execute_step(plan.steps[1])
    assert out1.executed is True
    assert out2.executed is True
    assert ("launch_app", "notepad") in backend.calls
    assert ("write_text", "hello world") in backend.calls
    assert not any(op == "click" for op, _ in backend.calls)


def test_app_launch_safety_validation_allows_multiword_apps_and_blocks_shells() -> None:
    assert is_safe_app_launch_target("Google Chrome") is True
    assert is_safe_app_launch_target("Visual Studio Code") is True
    assert is_safe_app_launch_target("WhatsApp") is True
    assert is_safe_app_launch_target("whatsapp in brave") is True

    assert is_safe_app_launch_target("powershell -Command ls") is False
    assert is_safe_app_launch_target("cmd /c dir") is False
    assert is_safe_app_launch_target("notepad && calc") is False
    assert is_safe_app_launch_target("https://web.whatsapp.com") is False

    assert (
        classify_step_risk(
            "launch", "Open Google Chrome", model_risk="REVERSIBLE_UI", payload="Google Chrome"
        )
        == RiskTier.REVERSIBLE_UI
    )
    assert (
        classify_step_risk(
            "launch", "Open WhatsApp", model_risk="REVERSIBLE_UI", payload="whatsapp"
        )
        == RiskTier.REVERSIBLE_UI
    )


def test_resolver_prefers_native_whatsapp_lnk_or_aumid_when_installed(tmp_path: Path) -> None:
    menu_dir = tmp_path / "StartMenu"
    menu_dir.mkdir()
    (menu_dir / "Uninstall WhatsApp.lnk").write_text("", encoding="utf-8")
    lnk_file = menu_dir / "WhatsApp.lnk"
    lnk_file.write_text("", encoding="utf-8")

    resolver_lnk = DesktopAppResolver(
        start_menu_dirs=[menu_dir],
        program_dirs=[tmp_path / "Prog"],
        which_fn=lambda _: None,
        registry_app_path_fn=lambda _: None,
        start_apps_provider=lambda: {},
    )
    res_lnk = resolver_lnk.resolve_launch_plan("whatsapp")
    assert res_lnk.found_native is True
    assert res_lnk.kind == "lnk"
    assert res_lnk.executable == str(lnk_file)

    resolver_uwp = DesktopAppResolver(
        start_menu_dirs=[],
        program_dirs=[],
        which_fn=lambda _: None,
        registry_app_path_fn=lambda _: None,
        start_apps_provider=lambda: {
            "WhatsApp": "5319275A.WhatsAppDesktop_cv1g1gvanyjgm!App",
            "Excel": "Microsoft.Office.EXCEL.EXE.15",
        },
    )
    res_uwp = resolver_uwp.resolve_launch_plan("WhatsApp")
    assert res_uwp.found_native is True
    assert res_uwp.kind == "aumid"
    assert res_uwp.executable.startswith("5319275A.WhatsAppDesktop")

    res_excel = resolver_uwp.resolve_launch_plan("excel")
    assert res_excel.found_native is True
    assert res_excel.kind == "aumid"


def test_resolver_falls_back_to_installed_browser_when_whatsapp_missing(
    tmp_path: Path,
) -> None:
    prog_dir = tmp_path / "ProgramFiles"
    brave_exe = prog_dir / "BraveSoftware" / "Brave-Browser" / "Application" / "brave.exe"
    brave_exe.parent.mkdir(parents=True)
    brave_exe.write_text("", encoding="utf-8")

    resolver_brave_only = DesktopAppResolver(
        start_menu_dirs=[],
        program_dirs=[prog_dir],
        which_fn=lambda _: None,
        registry_app_path_fn=lambda _: None,
        start_apps_provider=lambda: {},
    )
    res = resolver_brave_only.resolve_launch_plan("whatsapp")
    assert res.found_native is False
    assert res.kind == "browser_url"
    assert res.browser_name == "Brave Browser"
    assert res.executable == str(brave_exe)
    assert res.args == ["https://web.whatsapp.com"]

    edge_exe = prog_dir / "Microsoft" / "Edge" / "Application" / "msedge.exe"
    edge_exe.parent.mkdir(parents=True)
    edge_exe.write_text("", encoding="utf-8")

    resolver_edge_and_brave = DesktopAppResolver(
        start_menu_dirs=[],
        program_dirs=[prog_dir],
        which_fn=lambda _: None,
        registry_app_path_fn=lambda _: None,
        start_apps_provider=lambda: {},
    )
    # Default priority picks Edge over Brave, while explicit "whatsapp in brave" picks Brave.
    default_res = resolver_edge_and_brave.resolve_launch_plan("whatsapp")
    assert default_res.browser_name == "Microsoft Edge"
    explicit_res = resolver_edge_and_brave.resolve_launch_plan("whatsapp in brave")
    assert explicit_res.browser_name == "Brave Browser"

    empty_resolver = DesktopAppResolver(
        start_menu_dirs=[],
        program_dirs=[],
        which_fn=lambda _: None,
        registry_app_path_fn=lambda _: None,
        start_apps_provider=lambda: {},
    )
    with pytest.raises(AppLaunchError):
        empty_resolver.resolve_launch_plan("whatsapp")
    with pytest.raises(AppLaunchError):
        empty_resolver.resolve_launch_plan("nonexistent_app_xyz")


def test_whatsapp_send_plan_launches_reversibly_then_gates_send_hitl() -> None:
    steps = [
        {
            "intent": "Open WhatsApp",
            "action_type": "launch",
            "target_element_id": "active_screen",
            "sanitized_payload": "whatsapp",
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Launch WhatsApp desktop or web fallback",
        },
        {
            "intent": "Type greeting message",
            "action_type": "type",
            "target_element_id": "focused_window",
            "sanitized_payload": "hello team",
            "risk_tier": "REVERSIBLE_UI",
            "rationale": "Draft WhatsApp message",
        },
        {
            "intent": "Send WhatsApp message",
            "action_type": "key",
            "target_element_id": "focused_window",
            "sanitized_payload": "enter",
            "risk_tier": "EXTERNAL_COMMIT",
            "rationale": "Send message to recipient",
        },
    ]

    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200, json={"choices": [{"message": {"content": json.dumps({"steps": steps})}}]}
        )

    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    enclave = PIIEnclave(ocr_fn=lambda _: [])
    frame = np.full((300, 400, 3), 240, dtype=np.uint8)

    with client, PlannerAgent(client=client, enclave=enclave) as planner:
        plan = planner.compile_plan(
            command="send a whatsapp message saying hello team",
            elements=[],
            window_title="Desktop",
            masked_frame=frame,
        )

    assert plan.steps[0].risk_tier == RiskTier.REVERSIBLE_UI
    assert plan.steps[1].risk_tier == RiskTier.REVERSIBLE_UI
    assert plan.steps[2].risk_tier == RiskTier.EXTERNAL_COMMIT

    backend = _LaunchSpyBackend()
    executor = OSKinematicsExecutor(
        vault=enclave.vault, policy_gate=PolicyGate(), backend=backend, bus=InMemoryEventBus()
    )
    assert executor.execute_step(plan.steps[0]).executed is True
    assert ("launch_app", "whatsapp") in backend.calls
    assert executor.execute_step(plan.steps[2]).executed is False
    approved = executor.execute_step(
        plan.steps[2],
        approval_decision=ApprovalDecision(step_id=plan.steps[2].step_id, approved=True),
    )
    assert approved.executed is True


def test_close_desktop_app_skips_both_taskdive_window_titles() -> None:
    windows = [(101, "TaskDive", "pythonw"), (102, "TaskDive Spotlight", "pythonw")]
    with pytest.raises(AppLaunchError, match="not open"):
        close_desktop_app(
            "TaskDive",
            windows_provider=lambda: windows,
            close_hwnd_fn=lambda hwnd: pytest.fail("Must not close the command bar"),
        )


def test_close_desktop_app_targets_only_matching_app_and_never_antigravity() -> None:
    windows = [
        (101, "TaskDive-AI-Agent-Hackathon-2026 - Antigravity IDE", "antigravity"),
        (102, "TaskDive Spotlight", "python"),
        (103, "Untitled - Notepad", "notepad"),
    ]
    closed_hwnds: list[int] = []

    msg = close_desktop_app(
        "notepad",
        windows_provider=lambda: windows,
        close_hwnd_fn=lambda hwnd: closed_hwnds.append(hwnd) or True,
    )
    assert msg == "Closed notepad"
    assert closed_hwnds == [103]
    assert 101 not in closed_hwnds
    assert 102 not in closed_hwnds

    with pytest.raises(AppLaunchError, match="not open"):
        close_desktop_app(
            "calculator",
            windows_provider=lambda: windows,
            close_hwnd_fn=lambda hwnd: True,
        )

    assert (
        classify_step_risk(
            "close_app", "Close Notepad", model_risk="REVERSIBLE_UI", payload="notepad"
        )
        == RiskTier.REVERSIBLE_UI
    )
    assert (
        classify_step_risk(
            "close_app", "Close shell", model_risk="REVERSIBLE_UI", payload="powershell"
        )
        == RiskTier.EXTERNAL_COMMIT
    )


def test_desktop_file_and_folder_discovery_for_pdfs_and_named_files(tmp_path: Path) -> None:
    import os
    desktop_dir = tmp_path / "Desktop"
    desktop_dir.mkdir()
    old_pdf = desktop_dir / "Exp2 - 23.pdf"
    new_pdf = desktop_dir / "Evaluation 3.pdf"
    txt_file = desktop_dir / "eval2 pgm.txt"
    old_pdf.write_bytes(b"%PDF-1.4 old")
    new_pdf.write_bytes(b"%PDF-1.4 new")
    txt_file.write_text("print('ok')", encoding="utf-8")
    os.utime(old_pdf, (1000.0, 1000.0))
    os.utime(new_pdf, (2000.0, 2000.0))

    resolver = DesktopAppResolver(
        start_menu_dirs=[],
        program_dirs=[],
        which_fn=lambda _: None,
        registry_app_path_fn=lambda _: None,
        start_apps_provider=lambda: {},
        user_dirs_fn=lambda k: [desktop_dir] if k == "desktop" else [],
    )
    any_pdf = resolver.resolve_launch_plan("any pdf in desktop")
    assert any_pdf.kind == "file"
    assert any_pdf.display_name == "Evaluation 3.pdf"

    named_txt = resolver.resolve_launch_plan("eval2 pgm")
    assert named_txt.kind == "file"
    assert named_txt.display_name == "eval2 pgm.txt"

    folder = resolver.resolve_launch_plan("desktop folder")
    assert folder.kind == "folder"
    assert folder.executable == str(desktop_dir)


def test_close_task_manager_even_with_protected_empty_stem_or_blocked_wm_close() -> None:
    # Simulate elevated Taskmgr where OpenProcess failed (stem="") and WM_CLOSE fails.
    windows = [(501, "Task Manager", "")]
    with pytest.raises(AppLaunchError, match="Administrator"):
        close_desktop_app(
            "taskmgr",
            windows_provider=lambda: windows,
            close_hwnd_fn=lambda hwnd: False,
        )

    closed: list[int] = []
    assert (
        close_desktop_app(
            "taskmgr",
            windows_provider=lambda: windows,
            close_hwnd_fn=lambda hwnd: closed.append(hwnd) or True,
        )
        == "Closed taskmgr"
    )
    assert closed == [501]


def test_default_app_discovery_cache_avoids_repeated_powershell_calls(
    monkeypatch, tmp_path
) -> None:
    from taskdive.agents import (
        app_launcher,
        clear_app_discovery_cache,
        warm_app_discovery_cache,
    )

    calls = 0

    def fake_start_apps():
        nonlocal calls
        calls += 1
        return {"Camera": "Microsoft.WindowsCamera_8wekyb3d8bbwe!App"}

    clear_app_discovery_cache()
    try:
        monkeypatch.setattr(app_launcher, "_default_start_apps", fake_start_apps)
        monkeypatch.setattr(
            app_launcher, "_default_start_menu_dirs", lambda: (tmp_path,)
        )
        warm_app_discovery_cache()
        res1 = DesktopAppResolver().resolve_launch_plan("camera")
        res2 = DesktopAppResolver().resolve_launch_plan("camera")
        assert calls == 1
        assert res1.kind == "aumid"
        assert res2.executable == "Microsoft.WindowsCamera_8wekyb3d8bbwe!App"
    finally:
        clear_app_discovery_cache()
