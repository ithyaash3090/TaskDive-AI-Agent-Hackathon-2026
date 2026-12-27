"""Test Spotlight's planner and visual/input boundaries without touching a desktop."""

import threading
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import httpx
import numpy as np
import pytest

from taskdive.agents.desktop_language import RejectedCommand
from taskdive.agents.desktop_plan import (
    MODEL,
    NLP_CONFIG,
    Action,
    DesktopError,
    compile_command,
    parse_direct_desktop_action,
)
from taskdive.agents.windows_desktop import (
    GuardedInput,
    WindowsDesktop,
    _calculator_button_ids,
    _requires_scientific_calculator,
    changed,
    locate_control,
    matches_result,
    menu_target,
)
from taskdive.enclave import PIIEnclave
from taskdive.graph.vlm_client import LlamaServerClient
from taskdive.schemas import BoundingBox, GroundSource, UIElementNode


def planner(*steps):
    client = Mock()
    client.infer_vision_json.return_value.parsed = {
        "steps": [{"action": action, "value": value} for action, value in steps]
    }
    return client


def test_type_literal_keeps_contents_out_of_model_and_preserves_exact_case():
    enclave = PIIEnclave()
    client = planner(("open", "Notepad.exe"), ("type", "[TEXT_1]"))
    literal = "Open Calculator and send mail to person@example.com"
    result = compile_command(f'open Notepad and write "{literal}"', client, enclave)
    args = client.infer_vision_json.call_args
    assert args.args[1] == 'open Notepad and write "[TEXT_1]"'
    assert args.kwargs["response_schema"]["properties"]["steps"]["maxItems"] == 8
    assert result.steps[0] == Action(action="open", value="notepad")
    assert enclave.vault.detokenize(result.steps[1].value) == literal


@pytest.mark.parametrize(
    "command",
    [
        "do not open calculator",
        "don't open Calculator",
        "how do I open Calculator?",
        "delete files then open calculator",
        "send an email",
        "open calculator\nopen paint",
    ],
)
def test_reject_before_inference(command):
    client = planner(("open", "calculator"))
    with pytest.raises(DesktopError):
        compile_command(command, client, PIIEnclave())
    client.infer_vision_json.assert_not_called()


@pytest.mark.parametrize(
    ("command", "steps"),
    [
        ("open Notepad", [("open", "cmd.exe")]),
        ("open Notepad", [("open", "paint")]),
        ("open Notepad", [("open", "notepad"), ("undo", "")]),
        ("open Notepad", [("open", "notepad"), ("click", "file")]),
        ("open Notepad", [("open", "notepad"), ("type", "Notepad")]),
        ("open Notepad and type hello", [("open", "notepad")]),
        ("open Notepad and type hello", [("open", "notepad"), ("type", "hi")]),
        ("type open calculator", [("type", "[TEXT_1]"), ("open", "calculator")]),
        ("copy the selection", [("select_all", ""), ("copy", "")]),
        ("open calculator", [("open", "calculator"), ("unsupported", "")]),
        ("calculate 35 - 9", [("calculate", "35+9")]),
        ("calculate 35 - 9", [("calculate", "35-8")]),
        ("calculate 35 / 0", [("calculate", "35/0")]),
        ("calculate 35 + 9", [("calculate", "35+9;exit")]),
        ("open Notepad", [("hotkey", "ctrl+alt+delete")]),
        ("open Notepad", []),
        ("undo", [("undo", "")] * 9),
    ],
)
def test_entire_plan_is_validated_before_dispatch(command, steps):
    with pytest.raises(DesktopError):
        compile_command(command, planner(*steps), PIIEnclave())


def test_restoring_a_single_named_window_requires_the_actual_window_verb():
    plan = compile_command(
        "restore Calculator", planner(("switch", "calculator")), PIIEnclave()
    )
    assert [step.action for step in plan.steps] == ["switch", "restore"]


def test_named_window_is_selected_before_maximize():
    plan = compile_command(
        "maximize Notepad", planner(("maximize", "notepad")), PIIEnclave()
    )
    assert plan.steps == [
        Action(action="switch", value="notepad"),
        Action(action="maximize", value=""),
    ]


def test_two_window_plan_keeps_targets_in_order():
    steps = [
        ("switch", "notepad"),
        ("snap_left", ""),
        ("switch", "calculator"),
        ("snap_right", ""),
    ]
    plan = compile_command(
        "move Notepad to the left and Calculator to the right",
        planner(*steps),
        PIIEnclave(),
    )
    assert [(step.action, step.value) for step in plan.steps] == steps


@pytest.mark.parametrize(
    "command",
    [
        "open calculator and perform 1+1",
        "Open Calculator and do 1 + 1",
        "open calculator and add 1+1",
        "Open calc then perform one plus one",
    ],
)
def test_calculator_requests_use_local_controller(command):
    assert compile_command(command, None, PIIEnclave()).steps == [
        Action(action="open", value="calculator"),
        Action(action="calculate", value="1+1"),
    ]


def test_calculation_with_trailing_app_name():
    assert compile_command(
        "perform 1+1 calculation in calculator", None, PIIEnclave()
    ).steps == [Action(action="calculate", value="1+1")]


@pytest.mark.parametrize(
    "clause",
    [
        "add 1+!",
        "add 1-2",
        "perform 1+",
        "do something",
        "do I add 1+1?",
        "do I save the result?",
        "do not add 1+1",
    ],
)
def test_unclear_calculation_never_falls_back_to_vision(clause):
    with pytest.raises(RejectedCommand):
        compile_command(f"open calculator and {clause}", None, PIIEnclave())


def test_natural_arithmetic_is_checked_before_and_after():
    plan = compile_command(
        "calculate 6 times 7", planner(("calculate", "6 * 7")), PIIEnclave()
    )
    assert plan.steps[0].value == "6*7"
    assert matches_result("6*7", "42")
    assert matches_result("3-6", "−3")
    assert matches_result("4+5*3", "19")
    assert matches_result("1000/3", "333.333333333333")
    assert not matches_result("6*7", "41")
    assert not matches_result("6*7", "Error")


def test_bodmas_arithmetic_parsing_evaluation_and_calculator_buttons():
    plan = compile_command("24x34x(65-55)+43", None, PIIEnclave())
    assert plan.steps == [Action(action="calculate", value="24*34*(65-55)+43")]
    assert matches_result("24*34*(65-55)+43", "8,203")
    assert not matches_result("24*34*(65-55)+43", "100")

    implicit_plan = compile_command(
        "open calculator and calculate 2(3+4) + 5", None, PIIEnclave()
    )
    assert implicit_plan.steps == [
        Action(action="open", value="calculator"),
        Action(action="calculate", value="2*(3+4)+5"),
    ]
    assert matches_result("2*(3+4)+5", "19")

    neg_plan = compile_command("calculate (-5 + 3) * 2", None, PIIEnclave())
    assert neg_plan.steps == [Action(action="calculate", value="(-5+3)*2")]
    assert matches_result("(-5+3)*2", "−4")
    assert matches_result("(5-5)*2", "0")

    with pytest.raises(DesktopError, match="zero"):
        compile_command("calculate 1 / (5 - 5)", None, PIIEnclave())

    assert _requires_scientific_calculator("24*34*(65-55)+43") is True
    assert _requires_scientific_calculator("4+5*3") is True
    assert _requires_scientific_calculator("24*34") is False
    assert _calculator_button_ids("(-5+3)*2") == [
        "openParenthesisButton",
        "num5Button",
        "negateButton",
        "plusButton",
        "num3Button",
        "closeParenthesisButton",
        "multiplyButton",
        "num2Button",
        "equalButton",
    ]
    assert _calculator_button_ids("-(3+4)") == [
        "openParenthesisButton",
        "num0Button",
        "minusButton",
        "openParenthesisButton",
        "num3Button",
        "plusButton",
        "num4Button",
        "closeParenthesisButton",
        "closeParenthesisButton",
        "equalButton",
    ]


def test_local_server_identity_and_schema():
    def request(req):
        import json

        assert req.url.host == "127.0.0.1" and req.url.port == 8081
        if req.url.path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": str(MODEL)}]})
        payload = json.loads(req.content)
        assert payload["response_format"]["schema"]["additionalProperties"] is False
        assert payload["messages"][1]["content"] == "open Notepad"
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": '{"steps":[{"action":"open","value":"notepad"}]}'
                        }
                    }
                ]
            },
        )

    with LlamaServerClient(NLP_CONFIG, httpx.MockTransport(request)) as client:
        assert client.serves_configured_model()
        assert (
            compile_command("open Notepad", client, PIIEnclave()).steps[0].value
            == "notepad"
        )


def test_wrong_local_model_is_detected():
    transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"data": [{"id": "other.gguf"}]})
    )
    with LlamaServerClient(NLP_CONFIG, transport) as client:
        assert not client.serves_configured_model()


def icon():
    image = np.zeros((24, 24, 3), dtype=np.uint8)
    cv2.rectangle(image, (3, 3), (20, 20), (255, 255, 255), 2)
    cv2.line(image, (5, 14), (13, 16), (200, 200, 200), 2)
    return image


def test_opencv_refinds_offset_icon_and_rejects_blank_frames():
    target = icon()
    region = np.zeros((60, 64, 3), dtype=np.uint8)
    assert not locate_control(target, region)
    region[10:34, 15:39] = target
    assert locate_control(target, region) == (27, 22)
    assert not locate_control(np.zeros_like(target), region)
    assert not locate_control(region, target)
    assert changed(target, np.zeros_like(target))
    assert not changed(target, target.copy())


def test_reject_covered_icon_before_click():
    auto = Mock()
    desktop = WindowsDesktop(auto, threading.Event(), PIIEnclave())
    desktop.capture = Mock()
    desktop.capture.capture_region.return_value.image_bgr = icon()
    desktop.executor = Mock()
    auto.ControlFromPoint.return_value = SimpleNamespace(
        IsEnabled=True, Name="Unexpected"
    )
    node = UIElementNode(
        element_id="notepad",
        name="Notepad",
        bounds=BoundingBox(x=120, y=30, width=24, height=24),
        source=GroundSource.UIA_FAST_PATH,
    )
    with pytest.raises(DesktopError, match="covered"):
        desktop.click(node)
    desktop.executor.execute_step.assert_not_called()


def test_menu_and_inner_button_share_one_target_but_distinct_positions_are_ambiguous():
    menu = UIElementNode(
        element_id="File",
        name="File",
        control_type="MenuItemControl",
        bounds=BoundingBox(x=120, y=30, width=24, height=24),
        source=GroundSource.UIA_FAST_PATH,
    )
    inner = menu.model_copy(
        update={"control_type": "ButtonControl", "element_id": "ContentButton"}
    )
    assert menu_target([menu, inner], "file") == menu
    inner.bounds = inner.bounds.model_copy(update={"x": 300})
    with pytest.raises(DesktopError):
        menu_target([menu, inner], "file")


def test_lost_focus_and_cancellation_block_dispatch():
    stop = threading.Event()
    auto = Mock()
    desktop = WindowsDesktop(auto, stop, PIIEnclave())
    desktop.hwnd = 123
    desktop.app = "notepad"
    auto.GetForegroundWindow.return_value = 456
    with pytest.raises(DesktopError, match="Focus changed"):
        desktop.perform(Action(action="type", value="example"))
    auto.GetFocusedControl.assert_not_called()
    stop.set()
    with pytest.raises(DesktopError, match="Stopped"):
        desktop.perform(Action(action="open", value="notepad"))
    auto.GetForegroundControl.assert_not_called()


def test_focus_loss_after_pointer_travel_blocks_click():
    backend = GuardedInput(Mock(side_effect=[None, DesktopError("Stopped.")]))
    backend._pag = Mock()
    backend.move_to(3, 4)
    with pytest.raises(DesktopError):
        backend.click(3, 4)
    backend._pag.click.assert_not_called()


def test_typing_refuses_to_replace_existing_selection():
    desktop = WindowsDesktop(Mock(), threading.Event(), PIIEnclave())
    editor = Mock()
    editor.GetTextPattern.return_value.GetSelection.return_value = [Mock()]
    desktop.notepad_editor = Mock(return_value=editor)
    with pytest.raises(DesktopError, match="selection"):
        desktop.type_text("example")


def test_notepad_restores_document_focus_after_menu():
    auto = Mock()
    desktop = WindowsDesktop(auto, threading.Event(), PIIEnclave())
    desktop.app = "notepad"
    desktop.hwnd = 101
    auto.GetForegroundWindow.return_value = 101
    auto.ControlFromHandle.return_value.ClassName = "Notepad"
    menu = Mock(ControlTypeName="MenuItemControl")
    editor = Mock(
        ControlTypeName="DocumentControl",
        ClassName="RichEditD2DPT",
        IsOffscreen=False,
        HasKeyboardFocus=True,
    )
    editor.GetTopLevelControl.return_value.NativeWindowHandle = 101
    auto.GetFocusedControl.side_effect = [menu, editor]
    auto.WalkControl.return_value = [(menu, 1), (editor, 2)]
    assert desktop.notepad_editor() is editor
    editor.SetFocus.assert_called_once()


def test_switch_cannot_launch_when_no_window_exists():
    auto = Mock()
    desktop = WindowsDesktop(auto, threading.Event(), PIIEnclave())
    auto.GetProcesses.return_value = []
    auto.GetRootControl.return_value.GetChildren.return_value = []
    desktop.click = Mock()
    with pytest.raises(DesktopError, match="first"):
        desktop.open_app("notepad", switch=True)
    desktop.click.assert_not_called()


def test_desktop_controller_compiles_and_launches_whatsapp_via_browser_fallback(monkeypatch):
    plan = compile_command(
        "open whatsapp", planner(("open", "whatsapp")), PIIEnclave()
    )
    assert plan.steps == [Action(action="open", value="whatsapp")]

    auto = Mock()
    auto.GetForegroundWindow.return_value = 10
    fg = Mock(NativeWindowHandle=42, ProcessId=77, ClassName="Chrome_WidgetWin_1")
    auto.GetForegroundControl.return_value = fg
    auto.ControlFromHandle.return_value = fg
    auto.GetProcesses.return_value = [SimpleNamespace(pid=77, exeName="chrome.exe")]

    desktop = WindowsDesktop(auto, threading.Event(), PIIEnclave())
    desktop.frame = lambda: np.zeros((40, 40, 3), dtype=np.uint8)
    monkeypatch.setattr(
        "taskdive.agents.windows_desktop.visible_shape",
        lambda _: True,
    )
    launched = []
    fake_res = SimpleNamespace(
        display_name="WhatsApp Web",
        kind="browser_url",
        browser_name="Google Chrome",
        executable="C:/Chrome/chrome.exe",
        args=["https://web.whatsapp.com"],
    )
    monkeypatch.setattr(
        "taskdive.agents.windows_desktop.DesktopAppResolver.resolve_launch_plan",
        lambda _self, app: fake_res,
    )
    monkeypatch.setattr(
        "taskdive.agents.windows_desktop.execute_launch_resolution",
        lambda res: launched.append(res),
    )

    msg = desktop.perform(plan.steps[0])
    assert launched == [fake_res]
    assert msg == "WhatsApp Web opened in Google Chrome"
    assert desktop.app == "chrome"


def test_zero_llm_library_nlp_compiles_diverse_requests_without_second_model() -> None:
    enclave = PIIEnclave()
    assert compile_command("open notepad", None, enclave).steps == [
        Action(action="open", value="notepad")
    ]
    assert compile_command("close notepad", None, enclave).steps == [
        Action(action="close", value="notepad")
    ]
    assert compile_command("open whatsapp", None, enclave).steps == [
        Action(action="open", value="whatsapp")
    ]
    assert compile_command("open calculator and calculate 23 + 19", None, enclave).steps == [
        Action(action="open", value="calculator"),
        Action(action="calculate", value="23+19"),
    ]
    typed = compile_command("open notepad and write 'hello team'", None, enclave)
    assert typed.steps[0] == Action(action="open", value="notepad")
    assert typed.steps[1].action == "type"
    assert enclave.vault.detokenize(typed.steps[1].value) == "hello team"
    assert compile_command("make chrome bigger", None, enclave).steps == [
        Action(action="switch", value="chrome"),
        Action(action="maximize", value=""),
    ]


def test_windows_desktop_close_delegates_to_targeted_close_only(monkeypatch) -> None:
    desktop = WindowsDesktop(Mock(), threading.Event(), PIIEnclave())
    closed: list[str] = []
    monkeypatch.setattr(
        "taskdive.agents.windows_desktop.close_desktop_app",
        lambda app: closed.append(app) or f"Closed {app}",
    )
    assert desktop.perform(Action(action="close", value="notepad")) == "Closed notepad"
    assert closed == ["notepad"]


def test_creative_writing_prompts_escalate_to_vision_ai_instead_of_literal_typing() -> None:
    enclave = PIIEnclave()
    with pytest.raises(DesktopError, match="Creative or long-form"):
        compile_command("type about urself in 500 words in a new notepad", None, enclave)
    # Explicit quoted text remains literal fast-path.
    quoted = compile_command('open notepad and type "about urself"', None, enclave)
    assert quoted.steps[1].action == "type"
    assert enclave.vault.detokenize(quoted.steps[1].value) == "about urself"


def test_conversational_typos_and_direct_desktop_pdf_or_close(tmp_path) -> None:
    enclave = PIIEnclave()
    # Natural filler + typo on multi-word app name
    plan = compile_command("close the exisiting task mananger", None, enclave)
    assert plan.steps == [Action(action="close", value="taskmgr")]

    plan_chrome = compile_command("please close my running chrom window right now", None, enclave)
    assert plan_chrome.steps == [Action(action="close", value="chrome")]

    # Direct open any pdf on desktop
    desktop_dir = tmp_path / "Desktop"
    desktop_dir.mkdir()
    (desktop_dir / "Experiment 3 qn.pdf").write_bytes(b"%PDF")
    from taskdive.agents import DesktopAppResolver

    resolver = DesktopAppResolver(
        start_menu_dirs=[],
        program_dirs=[],
        which_fn=lambda _: None,
        registry_app_path_fn=lambda _: None,
        start_apps_provider=lambda: {},
        user_dirs_fn=lambda k: [desktop_dir] if k == "desktop" else [],
    )
    act = parse_direct_desktop_action("open any pdf in desktop", resolver=resolver)
    assert act == Action(action="open", value="any pdf in desktop")

    # Arbitrary non-catalog window close
    assert parse_direct_desktop_action("close Keil uVision4", resolver=resolver) == Action(
        action="close", value="Keil uVision4"
    )
    # "open anything" stays rejected
    assert parse_direct_desktop_action("open anything", resolver=resolver) is None

    # Natural "go to <site>" and installed StartApps open cleanly without vision fallback
    youtube_plan = compile_command("go to youtube", None, enclave)
    assert youtube_plan.steps == [Action(action="open", value="youtube")]

    camera_resolver = DesktopAppResolver(
        start_menu_dirs=[],
        program_dirs=[],
        which_fn=lambda _: None,
        registry_app_path_fn=lambda _: None,
        start_apps_provider=lambda: {"Camera": "Microsoft.WindowsCamera_8wekyb3d8bbwe!App"},
        user_dirs_fn=lambda _: [],
    )
    assert parse_direct_desktop_action("open camera", resolver=camera_resolver) == Action(
        action="open", value="camera"
    )
    browser_resolver = DesktopAppResolver(
        start_menu_dirs=[],
        program_dirs=[],
        which_fn=lambda exe: "/usr/bin/google-chrome" if "chrome" in exe else None,
        registry_app_path_fn=lambda _: None,
        start_apps_provider=lambda: {},
        user_dirs_fn=lambda _: [],
    )
    assert parse_direct_desktop_action(
        "open whatsapp web", resolver=browser_resolver
    ) == Action(action="open", value="whatsapp web")


def test_excel_and_word_blank_workbook_compile_and_execute(monkeypatch) -> None:
    from taskdive.agents.in_app import desktop_steps
    from taskdive.agents.windows_desktop import WindowsDesktop

    enclave = PIIEnclave()
    assert desktop_steps("open a new blank workbook in excel", enclave) == [
        Action(action="open", value="excel"),
        Action(action="new_tab", value=""),
    ]
    assert desktop_steps("create a new blank workbook in excel", enclave) == [
        Action(action="open", value="excel"),
        Action(action="new_tab", value=""),
    ]
    assert desktop_steps("open a new blank document in word", enclave) == [
        Action(action="open", value="word"),
        Action(action="new_tab", value=""),
    ]
    assert desktop_steps("open a new blank presentation in powerpoint", enclave) == [
        Action(action="open", value="powerpoint"),
        Action(action="new_tab", value=""),
    ]

    # When Excel Start screen shows Blank workbook, invoke it; otherwise ctrl+n.
    dispatched: list[tuple[str, str]] = []
    invoked: list[str] = []

    class FakeBtn:
        ControlTypeName = "ListItemControl"
        IsOffscreen = False
        IsEnabled = True
        Name = "Blank workbook"

        def GetInvokePattern(self):
            return SimpleNamespace(Invoke=lambda: invoked.append("blank_workbook"))

    fake_auto = SimpleNamespace(
        ControlFromHandle=lambda _hwnd: "root",
        WalkControl=lambda _root, maxDepth=10: [(FakeBtn(), 1)],
    )
    desk = WindowsDesktop(fake_auto, SimpleNamespace(is_set=lambda: False), enclave)
    desk.app = "excel"
    desk.hwnd = 101
    desk.check = lambda: None
    desk.frame = lambda: "frame"
    desk.window_target = lambda: SimpleNamespace(bounds=None)
    desk.wait = lambda fn, _msg="": fn()
    desk.dispatch = lambda kind, _target, val: dispatched.append((kind, val))
    monkeypatch.setattr(
        "taskdive.agents.windows_desktop.changed", lambda _before, _after: True
    )

    assert desk.perform(Action(action="new_tab", value="")) == "Excel · new tab"
    assert invoked == ["blank_workbook"]
    assert dispatched == []

    # Without Start-screen tile (already in a workbook), fall back to ctrl+n.
    fake_auto.WalkControl = lambda _root, maxDepth=10: []
    assert desk.perform(Action(action="new_tab", value="")) == "Excel · new tab"
    assert dispatched == [("hotkey", "ctrl+n")]

    # PowerPoint also supports blank presentations from Start screen or ctrl+n.
    FakeBtn.Name = "Blank Presentation"
    fake_auto.WalkControl = lambda _root, maxDepth=10: [(FakeBtn(), 1)]
    desk.app = "powerpoint"
    assert desk.perform(Action(action="new_tab", value="")) == "Powerpoint · new tab"
    assert invoked == ["blank_workbook", "blank_workbook"]


def test_genz_shortforms_and_comerror_step2_recovery(monkeypatch) -> None:
    from taskdive.agents.in_app import desktop_steps
    from taskdive.agents.windows_desktop import WindowsDesktop

    enclave = PIIEnclave()
    assert desktop_steps("yo bruh open ppt and new slide rn", enclave) == [
        Action(action="open", value="powerpoint"),
        Action(action="new_tab", value=""),
    ]
    assert desktop_steps("open a blank ppt", enclave) == [
        Action(action="open", value="powerpoint"),
        Action(action="new_tab", value=""),
    ]
    assert desktop_steps("open xl and new sheet", enclave) == [
        Action(action="open", value="excel"),
        Action(action="new_tab", value=""),
    ]
    assert desktop_steps("open word and new doc", enclave) == [
        Action(action="open", value="word"),
        Action(action="new_tab", value=""),
    ]
    assert desktop_steps("open np and type hello", enclave)[0] == Action(
        action="open", value="notepad"
    )
    assert desktop_steps("open calci and 25 * 4", enclave) == [
        Action(action="open", value="calculator"),
        Action(action="calculate", value="25*4"),
    ]

    # Simulate transient COMError while PowerPoint Backstage finishes loading,
    # then verify Step 2 recovers cleanly and clicks Blank Presentation.
    attempts = 0
    invoked: list[str] = []

    class TransientCtrl:
        ControlTypeName = "ListItemControl"
        IsOffscreen = False
        IsEnabled = True
        Name = "Blank Presentation"

        def GetInvokePattern(self):
            return SimpleNamespace(Invoke=lambda: invoked.append("ppt_blank"))

    def flaky_walk(_root, maxDepth=10):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("transient UIA COM error")
        return [(TransientCtrl(), 1)]

    desk = WindowsDesktop(
        SimpleNamespace(ControlFromHandle=lambda _h: "root", WalkControl=flaky_walk),
        SimpleNamespace(is_set=lambda: False),
        enclave,
    )
    desk.app = "powerpoint"
    desk.hwnd = 202
    desk.check = lambda: None
    desk.frame = lambda: "frame"
    desk.window_target = lambda: SimpleNamespace(bounds=None)
    desk.wait = lambda fn, _msg="": fn()
    desk.wait_for_change = lambda _before, _msg="": None
    monkeypatch.setattr(
        "taskdive.agents.windows_desktop.changed", lambda _before, _after: True
    )
    monkeypatch.setattr("taskdive.agents.windows_desktop.time.sleep", lambda _s: None)

    assert desk.perform(Action(action="new_tab", value="")) == "Powerpoint · new tab"
    assert attempts == 2
    assert invoked == ["ppt_blank"]


def test_full_statements_and_cold_office_cursor_click(monkeypatch) -> None:
    from taskdive.agents.in_app import desktop_steps
    from taskdive.agents.windows_desktop import WindowsDesktop

    enclave = PIIEnclave()
    assert desktop_steps(
        "Could you please open PowerPoint and open a blank presentation for me",
        enclave,
    ) == [Action(action="open", value="powerpoint"), Action(action="new_tab", value="")]
    assert desktop_steps("open powerpoint and open a blank one", enclave) == [
        Action(action="open", value="powerpoint"),
        Action(action="new_tab", value=""),
    ]
    assert desktop_steps("open excel and create a new one", enclave) == [
        Action(action="open", value="excel"),
        Action(action="new_tab", value=""),
    ]
    assert desktop_steps("open chrome and open a new tab", enclave) == [
        Action(action="open", value="chrome"),
        Action(action="new_tab", value=""),
    ]
    with pytest.raises(DesktopError):
        desktop_steps("open a blank one", enclave)

    # Simulate cold-start PowerPoint where Backstage finishes loading after 2 scans
    # and moves cursor onto Blank Presentation BoundingRectangle to click it.
    scans = 0
    moves: list[tuple[int, int]] = []
    clicks: list[tuple[int, int]] = []

    class DelayedTile:
        ControlTypeName = "ListItemControl"
        IsOffscreen = False
        IsEnabled = True
        Name = "Blank Presentation"
        BoundingRectangle = SimpleNamespace(left=100, top=100, right=300, bottom=260)

    def delayed_walk(_root, maxDepth=10):
        nonlocal scans
        scans += 1
        if scans <= 2:
            return []
        if scans == 3:
            return [(DelayedTile(), 1)]
        return []

    def fake_ctrl(_hwnd):
        title = "Presentation1 - PowerPoint" if scans >= 4 else "PowerPoint"
        return SimpleNamespace(Name=title)

    desk = WindowsDesktop(
        SimpleNamespace(ControlFromHandle=fake_ctrl, WalkControl=delayed_walk),
        SimpleNamespace(is_set=lambda: False),
        enclave,
    )
    desk.app = "powerpoint"
    desk.hwnd = 303
    desk.check = lambda: None
    desk.frame = lambda: "frame"
    desk.window_target = lambda: SimpleNamespace(bounds=None)
    desk.wait = lambda fn, _msg="": fn()
    desk.wait_for_change = lambda _before, _msg="": None
    desk.input = SimpleNamespace(
        move_to=lambda x, y: moves.append((x, y)),
        click=lambda x, y: clicks.append((x, y)),
    )
    monkeypatch.setattr("taskdive.agents.windows_desktop.time.sleep", lambda _s: None)

    assert desk.perform(Action(action="new_tab", value="")) == "Powerpoint · new tab"
    assert moves == [(200, 180)]
    assert clicks == [(200, 180)]


@pytest.mark.parametrize(
    "command,new_document",
    [
        ("say about Virat Kohli in notepad", False),
        ("open notepad and say something about Virat Kohli", False),
        ("write about Virat Kohli in a new notepad", True),
        ("type about Virat Kohli in Notepad", False),
        ("tell me a few words about Virat Kohli in Notepad", False),
    ],
)
def test_notepad_topic_prompts(command, new_document):
    from taskdive.agents.in_app import NotepadWriteRequest, desktop_steps

    assert desktop_steps(command, PIIEnclave()) == [
        Action(action="open", value="notepad"),
        NotepadWriteRequest("write a short paragraph about Virat Kohli", new_document),
    ]


def test_quoted_notepad_topic_remains_literal():
    from taskdive.agents.in_app import desktop_steps

    enclave = PIIEnclave()
    _, step = desktop_steps('open notepad and type "say about Virat Kohli"', enclave)
    assert step.action == "type"
    assert enclave.vault.detokenize(step.value) == "say about Virat Kohli"


def test_notepad_repeat_expansion_and_local_generative_writing(monkeypatch) -> None:
    from taskdive.agents.in_app import NotepadWriteRequest, desktop_steps
    from taskdive.agents.windows_desktop import WindowsDesktop

    enclave = PIIEnclave()
    # Deterministic repetition expansion (100 times on separate lines, plus quoted comma mode)
    rep_steps = desktop_steps("open notepad and type ithyaash 100 times", enclave)
    assert rep_steps[0] == Action(action="open", value="notepad")
    assert rep_steps[1].action == "type"
    expanded = enclave.vault.detokenize(rep_steps[1].value)
    assert expanded.splitlines() == ["ithyaash"] * 100

    enclave2 = PIIEnclave()
    comma_steps = desktop_steps('open notepad and type "hi" 4 times with commas', enclave2)
    assert enclave2.vault.detokenize(comma_steps[1].value) == "hi, hi, hi, hi"

    # Quoted generative-looking words remain literal
    enclave3 = PIIEnclave()
    lit_steps = desktop_steps('open notepad and write "write a poem"', enclave3)
    assert lit_steps[1].action == "type"
    assert enclave3.vault.detokenize(lit_steps[1].value) == "write a poem"

    # Open-ended & creative Notepad requests route through NotepadWriteRequest
    assert desktop_steps("open notepad and write a poem about AI", enclave) == [
        Action(action="open", value="notepad"),
        NotepadWriteRequest("write a poem about AI", new_document=False),
    ]
    assert desktop_steps("open notepad and explain photosynthesis", enclave) == [
        Action(action="open", value="notepad"),
        NotepadWriteRequest("explain photosynthesis", new_document=False),
    ]
    assert desktop_steps("write python code for fibonacci in a new notepad", enclave) == [
        Action(action="open", value="notepad"),
        NotepadWriteRequest("write python code for fibonacci", new_document=True),
    ]

    # End-to-end WindowsDesktop execution of NotepadWriteRequest via local LlamaServerClient
    typed_payloads: list[str] = []

    class FakeClient:
        def __init__(self, *_a, **_kw):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            return False

        def infer_text(self, _sys, user_prompt, **_kw):
            return f"Generated content for: {user_prompt}"

    monkeypatch.setattr(
        "taskdive.agents.windows_desktop.LlamaServerClient", FakeClient
    )
    desk = WindowsDesktop(
        SimpleNamespace(),
        SimpleNamespace(is_set=lambda: False),
        enclave,
    )
    desk.app = "notepad"
    desk.check = lambda: None
    desk.type_text = lambda tok: typed_payloads.append(
        enclave.vault.detokenize(tok)
    ) or "Text inserted in Notepad"

    assert (
        desk.perform(NotepadWriteRequest("explain AI", new_document=True))
        == "Text inserted in Notepad"
    )
    assert desk.fresh_document is True
    assert typed_payloads == ["Generated content for: explain AI"]


def test_clear_notepad_background_windows_and_typo_topics() -> None:
    from taskdive.agents.in_app import (
        ClearNotepadRequest,
        NotepadWriteRequest,
        ViewCommand,
        desktop_steps,
    )
    from taskdive.agents.windows_desktop import WindowsDesktop

    enclave = PIIEnclave()
    assert desktop_steps("clear the content in notepad", enclave) == [
        ClearNotepadRequest(use_foreground=False)
    ]
    assert desktop_steps("in notepad clear everything", enclave) == [
        ClearNotepadRequest(use_foreground=False)
    ]
    assert desktop_steps("clear content", enclave, foreground=77) == [
        ClearNotepadRequest(use_foreground=True)
    ]
    assert desktop_steps("clsoe this notepad", enclave) == [
        Action(action="close", value="notepad")
    ]
    assert desktop_steps("close this tab", enclave, foreground=77) == [
        ViewCommand("close this tab", 77)
    ]
    assert desktop_steps("name of prime minister of india in notepad", enclave) == [
        Action(action="open", value="notepad"),
        NotepadWriteRequest("name of prime minister of india", new_document=False),
    ]

    # ClearNotepadRequest focuses running/background Notepad and clears via ctrl+a + backspace
    doc_text = ["Existing text in notepad"]
    dispatched: list[tuple[str, str]] = []
    switched: list[tuple[str, bool]] = []

    class FakePattern:
        class _Range:
            @staticmethod
            def GetText(_limit):
                return doc_text[0]

        DocumentRange = _Range()

    desk = WindowsDesktop(
        SimpleNamespace(GetForegroundControl=lambda: None),
        SimpleNamespace(is_set=lambda: False),
        enclave,
    )
    desk.check = lambda: None
    desk.open_app = lambda app, *, switch=False: switched.append((app, switch)) or setattr(desk, "app", app)
    desk.notepad_editor = lambda: SimpleNamespace(GetTextPattern=lambda: FakePattern())
    desk.window_target = lambda: SimpleNamespace(bounds=None)
    desk.wait = lambda fn, _msg="": fn()

    def fake_dispatch(kind, _target, key):
        dispatched.append((kind, key))
        if key == "backspace":
            doc_text[0] = ""

    desk.dispatch = fake_dispatch

    assert (
        desk.perform(ClearNotepadRequest(use_foreground=False))
        == "Cleared content in Notepad"
    )
    assert switched == [("notepad", True)]
    assert dispatched == [("hotkey", "ctrl+a"), ("hotkey", "backspace")]
    assert (
        desk.perform(ClearNotepadRequest(use_foreground=False))
        == "Notepad is already empty"
    )
