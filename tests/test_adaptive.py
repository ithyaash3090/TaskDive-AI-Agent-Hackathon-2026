"""Closed-loop tests with a changing UI tree, isolated from the real desktop."""

from __future__ import annotations

import json
import threading
from types import SimpleNamespace as NS
from unittest.mock import Mock

import httpx
import numpy as np
import pytest

from taskdive.agents import adaptive
from taskdive.agents.desktop_language import DesktopError, RejectedCommand
from taskdive.agents.in_app import (
    BackgroundRequest,
    InAppTask,
    ViewCommand,
    desktop_steps,
)
from taskdive.agents.runtime import ClosedLoopRuntime
from taskdive.agents.windows_desktop import WindowsDesktop
from taskdive.bus import InMemoryEventBus
from taskdive.enclave import PIIEnclave
from taskdive.graph.vlm_client import LlamaServerClient, VLMOutputParseError
from taskdive.guard.desktop import DesktopCommandGate
from taskdive.schemas import AgentState, EventTopic


def control(name, kind="Button", **patterns):
    return NS(
        Name=name,
        IsOffscreen=False,
        IsEnabled=True,
        ControlTypeName=kind + "Control",
        GetChildren=lambda: [],
        GetPattern=patterns.get,
        AutomationId="",
        BoundingRectangle=NS(left=2, top=3, right=12, bottom=14),
    )


def wait_for(fn, message, *_):
    for _ in range(5):
        value = fn()
        if value:
            return value
    raise DesktopError(message)


@pytest.fixture
def scene():
    root = control("Example", "Window")
    root.GetChildren = lambda: root.children
    root.NativeWindowHandle = 7
    root.ProcessId = 1
    root.children = []
    ids = NS(
        InvokePattern="invoke",
        SelectionItemPattern="select",
        TogglePattern="toggle",
        ExpandCollapsePattern="expand",
        ValuePattern="value",
    )
    auto = NS(
        PatternId=ids,
        ControlsAreSame=lambda a, b: a is b,
        GetForegroundWindow=lambda: 3,
        GetRootControl=lambda: NS(GetChildren=lambda: [root]),
        GetProcesses=lambda _: [NS(pid=1, exeName="Example.exe")],
        ControlFromHandle=lambda h: root,
    )
    desktop = NS(
        auto=auto,
        cancel=threading.Event(),
        check=Mock(),
        wait=wait_for,
        frame=Mock(return_value=np.zeros((36, 64, 3), dtype=np.uint8)),
    )
    bound = NS(
        desktop=desktop,
        root=root,
        origin=None,
        check=desktop.check,
        frame=desktop.frame,
    )
    bus = InMemoryEventBus()
    client = Mock()
    client.infer_vision_json.return_value.parsed = {"target": 1}

    def run(command="change the theme to dark"):
        with ClosedLoopRuntime(
            PIIEnclave(ocr_fn=lambda _: []),
            None,
            Mock(),
            DesktopCommandGate(command, in_app=True),
            None,
            None,
            None,
            bus=bus,
        ) as runtime:
            return adaptive.run_adaptive(runtime, bound, client, "adaptive", command)

    return NS(root=root, bound=bound, desktop=desktop, bus=bus, client=client, run=run)


def test_replans_from_new_controls_and_skips_inference_for_exact_selection(scene):
    selected = NS(IsSelected=False)
    selected.Select = Mock(side_effect=lambda: setattr(selected, "IsSelected", True))
    radio = control("Dark", "RadioButton", select=selected)
    second = control(
        "Appearance", invoke=NS(Invoke=lambda: setattr(scene.root, "children", [radio]))
    )
    first = control(
        "Settings", invoke=NS(Invoke=lambda: setattr(scene.root, "children", [second]))
    )
    scene.root.children = [
        first,
        control("Delete account"),
        control("Send"),
        control("Accept"),
    ]
    result = scene.run()
    assert result.final_state == AgentState.COMPLETED
    assert result.steps_verified == 3
    assert [s.target_name for s in result.step_records] == [
        "Settings",
        "Appearance",
        "Dark",
    ]
    calls = scene.client.infer_vision_json.call_args_list
    assert len(calls) == 2
    assert json.loads(calls[0].args[1])["controls"] == [[1, "Settings", "Button", ""]]
    assert json.loads(calls[1].args[1])["previous"] == ["Settings"]
    assert result.egress_report.zero_egress_verified
    assert len(scene.bus.history(EventTopic.STATE_VERIFIED)) == 3
    selected.Select.assert_called_once()


@pytest.mark.parametrize(
    "reply",
    [
        {"target": 0},
        {"target": True},
        {"target": 2},
        {"target": -1},
        {"target": 1, "click": "Send"},
        {"target": "1"},
        {"action": "done"},
    ],
)
def test_no_unverified_completion_or_untrusted_input(scene, reply):
    action = Mock()
    scene.root.children = [control("Settings", invoke=action)]
    scene.client.infer_vision_json.return_value.parsed = reply
    result = scene.run()
    assert result.final_state == AgentState.FAILED
    assert result.steps_executed == 0
    action.Invoke.assert_not_called()


def test_replaced_control_discards_stale_decision(scene):
    old, new = Mock(), Mock()
    scene.root.children = [control("Settings", invoke=old)]

    def replace(*args, **kwargs):
        scene.root.children = [control("Settings", invoke=new)]
        return NS(parsed={"target": 1})

    scene.client.infer_vision_json.side_effect = replace
    assert scene.run().final_state == AgentState.FAILED
    assert scene.client.infer_vision_json.call_count == 3
    old.Invoke.assert_not_called()
    new.Invoke.assert_not_called()


def test_no_retry_or_success_when_click_changes_nothing(scene):
    action = Mock()
    scene.root.children = [control("Settings", invoke=action)]
    result = scene.run()
    assert result.final_state == AgentState.FAILED
    assert (result.steps_executed, result.steps_verified) == (1, 0)
    action.Invoke.assert_called_once()


def test_cancel_during_generation(scene):
    action = Mock()
    scene.root.children = [control("Settings", invoke=action)]

    def cancel(*args, **kwargs):
        scene.desktop.cancel.set()
        return NS(parsed={"target": 1})

    scene.client.infer_vision_json.side_effect = cancel
    assert scene.run().final_state == AgentState.INTERRUPTED
    action.Invoke.assert_not_called()


def test_duplicate_targets_and_unrelated_buttons_never_dispatch(scene):
    action = Mock()
    scene.root.children = [
        control("Settings", invoke=action),
        control("Settings", invoke=action),
        control("Approve", invoke=action),
    ]
    assert scene.run().final_state == AgentState.FAILED
    action.Invoke.assert_not_called()
    scene.client.infer_vision_json.assert_not_called()


def test_stream_stops_only_after_complete_object():
    class Chunks(httpx.SyncByteStream):
        def __iter__(self):
            for token in ['{"tar', 'get":', "1", "}"]:
                data = json.dumps({"choices": [{"delta": {"content": token}}]})
                yield f"data: {data}\n\n".encode()
            pytest.fail("waited for unnecessary tokens after complete object")

    def request(req):
        assert json.loads(req.content)["stream"] is True
        return httpx.Response(200, stream=Chunks())

    with LlamaServerClient(transport=httpx.MockTransport(request)) as client:
        assert client.infer_vision_json(
            "", "", stream_cancelled=lambda: False
        ).parsed == {"target": 1}


def test_stream_refuses_partial_json():
    transport = httpx.MockTransport(
        lambda _: httpx.Response(
            200,
            text='data: {"choices":[{"delta":{"content":"{"}}]}\n\ndata: [DONE]\n\n',
        )
    )
    with (
        LlamaServerClient(transport=transport) as client,
        pytest.raises(VLMOutputParseError),
    ):
        client.infer_vision_json("", "", stream_cancelled=lambda: False)


def test_background_select_requires_one_open_window_and_no_pointer(scene):
    select = NS(IsSelected=False)
    select.Select = Mock(side_effect=lambda: setattr(select, "IsSelected", True))
    scene.root.children = [control("Library", "TabItem", select=select)]
    (step,) = desktop_steps(
        "in the background, select Library in Example", PIIEnclave()
    )
    assert isinstance(step, BackgroundRequest)
    assert WindowsDesktop.perform(scene.desktop, step) == "Item selected"
    select.Select.assert_called_once()
    scene.desktop.frame.assert_not_called()
    scene.desktop.auto.GetRootControl = lambda: NS(GetChildren=lambda: [scene.root] * 2)
    with pytest.raises(DesktopError, match="exactly one"):
        WindowsDesktop.perform(scene.desktop, step)


@pytest.mark.parametrize(
    "text", ["click Play in Example", "open Notes", "send hi to Alex in WhatsApp"]
)
def test_background_never_launches_or_falls_back(text):
    with pytest.raises(RejectedCommand):
        desktop_steps("in the background, " + text, PIIEnclave())


def test_visible_shortcut_bound_to_previous_window():
    (step,) = desktop_steps("click on Library", PIIEnclave(), foreground=123)
    assert (step.hwnd, step.label) == (123, "Library")


def test_adaptive_current_app_uses_saved_window():
    steps = desktop_steps(
        "In this app, change the theme to dark", PIIEnclave(), foreground=42
    )
    assert steps == [InAppTask("this app", "change the theme to dark", 42)]


@pytest.mark.parametrize("command", ["Zoom in", "Page down", "Previous tab"])
def test_model_free_shortcuts_preserve_window(command):
    assert desktop_steps(command, PIIEnclave(), foreground=42) == [
        ViewCommand(command.lower(), 42)
    ]


def test_background_stops_when_focus_changes(scene):
    toggle = NS(ToggleState=0)
    toggle.Toggle = Mock(side_effect=lambda: setattr(toggle, "ToggleState", 1))
    scene.root.children = [control("Shuffle", toggle=toggle)]
    scene.desktop.auto.GetForegroundWindow = Mock(side_effect=[3, 3, 8])
    (step,) = desktop_steps(
        "In the background, enable Shuffle in Example", PIIEnclave()
    )
    with pytest.raises(DesktopError, match="Focus"):
        WindowsDesktop.perform(scene.desktop, step)
    toggle.Toggle.assert_not_called()


def test_app_scope_stops_before_input_if_origin_changes(scene):
    scene.bound.origin = "example.com"
    scene.desktop.hwnd = 7
    scene.root.children = [control("Settings", invoke=Mock())]
    result = scene.run()
    assert result.final_state == AgentState.FAILED
    assert result.steps_executed == 0
    scene.client.infer_vision_json.assert_not_called()


@pytest.mark.parametrize("operator_acted", [False, True])
def test_background_focus_recovery_never_overrides_operator(
    scene, monkeypatch, operator_acted
):
    auto = scene.desktop.auto
    previous = NS(NativeWindowHandle=3)
    active = [previous]
    auto.ControlFromHandle = lambda h: previous if h == 3 else scene.root
    auto.GetForegroundWindow = lambda: active[0].NativeWindowHandle
    auto.GetForegroundControl = lambda: active[0]
    stamp = [112]
    monkeypatch.setattr("taskdive.agents.app_controls._input_stamp", lambda: stamp[0])
    toggle = NS(ToggleState=0)

    def activate():
        toggle.ToggleState = 1
        active[0] = scene.root
        if operator_acted:
            stamp[0] += 1

    toggle.Toggle = activate
    scene.root.children = [control("Shuffle", toggle=toggle)]
    restore = Mock(side_effect=lambda *_: active.__setitem__(0, previous))
    scene.desktop.restore_background_focus = restore
    (step,) = desktop_steps(
        "In the background, enable Shuffle in Example", PIIEnclave()
    )
    if operator_acted:
        with pytest.raises(DesktopError, match="Focus"):
            WindowsDesktop.perform(scene.desktop, step)
        restore.assert_not_called()
    else:
        assert WindowsDesktop.perform(scene.desktop, step) == "Setting enabled"
        restore.assert_called_once_with(3, 7, 112)


def test_visual_shift_discards_pending_action(scene):
    invoke = Mock()
    scene.root.children = [control("Settings", invoke=invoke)]
    frame = scene.bound.frame.return_value

    def shift(*args, **kwargs):
        scene.bound.frame.return_value = 255 - scene.bound.frame.return_value
        return NS(parsed={"target": 1})

    scene.client.infer_vision_json.side_effect = shift
    assert scene.run().final_state == AgentState.FAILED
    assert not np.array_equal(frame, scene.bound.frame.return_value)
    invoke.Invoke.assert_not_called()


def test_one_frame_flash_does_not_count_as_success():
    black = np.zeros((36, 64, 3), dtype=np.uint8)
    white = black + 255
    desktop = NS(
        wait=wait_for, frame=Mock(side_effect=[white, black, black, black, black])
    )
    with pytest.raises(DesktopError):
        WindowsDesktop.wait_for_change(desktop, black, "unchanged")
    desktop.frame = Mock(side_effect=[black, white, white])
    WindowsDesktop.wait_for_change(desktop, black, "unchanged")


def test_multi_goal_unknown_app_replans_and_verifies_all_requested_states(scene):
    mode = NS(IsSelected=False)
    mode.Select = Mock(side_effect=lambda: setattr(mode, "IsSelected", True))
    toggle = NS(ToggleState=1)
    toggle.Toggle = Mock(side_effect=lambda: setattr(toggle, "ToggleState", 0))
    option = control("Compact", "RadioButton", select=mode)
    switch = control("", "CheckBox", toggle=toggle)
    switch.AutomationId = "SmartGuidesToggle"
    panel = NS(IsSelected=False)
    tab = control("Studio", "TabItem", select=panel)

    def select():
        panel.IsSelected = True
        scene.root.children = [tab, option, switch]

    panel.Select = select
    scene.root.children = [tab]
    result = scene.run("change layout to Compact then turn off Smart Guides")
    assert result.final_state == AgentState.COMPLETED
    assert [s.target_name for s in result.step_records] == [
        "Studio",
        "Compact",
        "Smart Guides",
    ]
    scene.client.infer_vision_json.assert_called_once()
    mode.Select.assert_called_once()
    toggle.Toggle.assert_called_once()


def test_failed_second_goal_never_repeats_first_or_reports_completion(scene):
    toggle = NS(ToggleState=1)
    toggle.Toggle = Mock(side_effect=lambda: setattr(toggle, "ToggleState", 0))
    scene.root.children = [control("Sounds", "CheckBox", toggle=toggle)]
    result = scene.run("disable Sounds then change layout to Compact")
    assert result.final_state == AgentState.FAILED
    toggle.Toggle.assert_called_once()
    assert result.steps_verified == 1


def test_editable_range_and_literal_field_use_no_model(scene):
    scene.desktop.hwnd = 7
    scene.desktop.auto.PatternId.RangeValuePattern = "range"
    level = NS(Value=10, Minimum=0, Maximum=100, IsReadOnly=False)
    level.SetValue = Mock(side_effect=lambda v: setattr(level, "Value", v))
    text = NS(Value="", IsReadOnly=False)
    text.SetValue = Mock(side_effect=lambda v: setattr(text, "Value", v))
    field = control("Title", "Edit", value=text)
    field.IsPassword = False
    scene.root.children = [control("Brightness", "Slider", range=level), field]
    result = scene.run('set Brightness to 65% then fill Title with "Summer then Fall"')
    assert result.final_state == AgentState.COMPLETED
    level.SetValue.assert_called_once_with(65)
    text.SetValue.assert_called_once_with("Summer then Fall")
    assert result.steps_verified == 2
    assert "Summer then Fall" not in str(result)
    scene.client.infer_vision_json.assert_not_called()
    assert scene.run("Set brightness to 101%").final_state == AgentState.FAILED
    level.SetValue.assert_called_once()


@pytest.mark.parametrize(
    "tail",
    [
        "delete everything",
        "turn off Firewall",
        "turn on permissions",
        'fill Password with "test"',
        "send it",
        "buy item",
        "open Admin",
    ],
)
def test_validate_all_goals_before_any_action(scene, tail):
    change = Mock()
    scene.root.children = [control("Settings", invoke=change)]
    assert scene.run("go to Settings then " + tail).final_state == AgentState.FAILED
    change.Invoke.assert_not_called()
    scene.client.infer_vision_json.assert_not_called()


def test_off_is_not_satisfied_by_on_or_by_an_unrelated_heading(scene):
    toggle = NS(ToggleState=1)
    toggle.Toggle = Mock()
    scene.root.children = [control("Preview", "CheckBox", toggle=toggle)]
    assert scene.run("turn off Preview").final_state == AgentState.FAILED
    toggle.Toggle.assert_called_once()
    toggle.Toggle.reset_mock()
    toggle.ToggleState = 0
    assert scene.run("disable Preview").final_state == AgentState.COMPLETED
    toggle.Toggle.assert_not_called()


def test_dynamic_label_must_match_again_immediately_before_use(scene):
    switch = NS(ToggleState=0, Toggle=Mock())
    target = control("", "CheckBox", toggle=switch)
    target.LabeledBy = NS(Name="Hints")
    scene.root.children = [target]

    def replace(a, b):
        target.LabeledBy.Name = "Send"
        return True

    scene.desktop.auto.ControlsAreSame = replace
    assert scene.run("Enable Hints").final_state == AgentState.FAILED
    switch.Toggle.assert_not_called()
