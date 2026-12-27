"""Exercise new capabilities without launching real apps or saving a Clock timer."""

from io import BytesIO
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from openpyxl import load_workbook
from pptx import Presentation

from taskdive.agents import documents, timers
from taskdive.agents.app_controls import _window_matches
from taskdive.agents.desktop_language import DesktopError, RejectedCommand
from taskdive.agents.in_app import InAppTask, desktop_steps
from taskdive.agents.personal import ScheduledCommand, schedule_task
from taskdive.enclave import PIIEnclave


@pytest.mark.parametrize(
    "text,kind",
    [
        (
            "Open Excel and create a monthly expense tracker with formulas",
            documents.Document,
        ),
        (
            "Open PowerPoint and create a five-slide presentation on planets",
            documents.Document,
        ),
        ("Open Windows Clock and set a timer for 10 minutes", timers.Timer),
        ("Set a 15 minute timer", timers.Timer),
        ("Open Designer and set opacity to 42%", InAppTask),
        (
            "Open Studio and go to Layout then change theme to dark then disable Sounds",
            InAppTask,
        ),
    ],
)
def test_scheduled_actions_preserve_intent(text, kind):
    task, launch = schedule_task(text)
    assert launch == 1
    direct = desktop_steps(text, PIIEnclave())
    assert isinstance(direct[0], kind)
    assert ScheduledCommand(task).plan(PIIEnclave()) == direct


@pytest.mark.parametrize(
    "command",
    [
        "Create a 14-slide deck in PowerPoint",
        "Open Excel and create a tracker then send it",
        "Open Excel and create a spreadsheet with columns Name, =CMD()",
        "Open Excel and create a spreadsheet with a macro",
        "Open PowerPoint and create a presentation then upload it",
        "Set a timer for 0 minutes",
        "Start a 48 hour timer",
    ],
)
def test_refuse_incomplete_or_unsafe_tasks(command):
    with pytest.raises(RejectedCommand):
        desktop_steps(command, PIIEnclave())


def test_explicit_columns_and_sum_open_only_verified_unique_workbooks(
    tmp_path, monkeypatch
):
    request = documents.document_request(
        "Create a spreadsheet with columns Date, Item and Amount and a total in Excel"
    )
    assert not request.needs_model
    launch = Mock()
    monkeypatch.setattr(documents.subprocess, "Popen", launch)
    monkeypatch.setattr(
        documents, "LlamaServerClient", Mock(side_effect=AssertionError)
    )

    def current():
        return NS(NativeWindowHandle=613, Name=launch.call_args.args[0][1])

    desktop = NS(
        check=Mock(),
        auto=NS(GetForegroundControl=current),
        identify=lambda window: "excel",
        wait=lambda test, *_: test(),
    )
    for _ in range(2):
        documents.create_document(desktop, request, "EXCEL.EXE", tmp_path)
    assert len(list(tmp_path.glob("*.xlsx"))) == 2
    for call in launch.call_args_list:
        program, path = call.args[0]
        assert program == "EXCEL.EXE"
        wb = load_workbook(path)
        assert [c.value for c in wb.active[1]] == ["Date", "Item", "Amount"]
        assert wb.active["C102"].value == "=SUM(C2:C101)"
    assert desktop.hwnd == 613


def test_presentation_is_readable_and_has_requested_slide_count():
    request = documents.document_request(
        "Open PowerPoint and make a three-slide deck about rivers"
    )
    data = {
        "slides": [
            {"title": name, "body": "Fresh water"}
            for name in ["Source", "River", "Delta"]
        ]
    }
    deck = Presentation(BytesIO(documents._presentation(request, data)))
    assert [s.shapes[0].text for s in deck.slides] == ["Source", "River", "Delta"]
    data["slides"].pop()
    with pytest.raises(DesktopError):
        documents._presentation(request, data)


def test_bad_model_output_never_opens_a_file(tmp_path, monkeypatch):
    request = documents.document_request(
        "Build an expense tracker with formulas in Excel"
    )
    monkeypatch.setattr(
        documents,
        "_content",
        lambda *args: {"columns": ["Date", "=1+2"], "sum_column": "Date"},
    )
    launch = Mock()
    monkeypatch.setattr(documents.subprocess, "Popen", launch)
    with pytest.raises(DesktopError):
        documents.create_document(Mock(), request, "EXCEL.EXE", tmp_path)
    assert not list(tmp_path.iterdir())
    launch.assert_not_called()


def test_packaged_app_binds_only_to_correct_child_identity(monkeypatch):
    plan = NS(kind="aumid", executable="Example!App")
    child = NS(ClassName="Windows.UI.Core.CoreWindow", ProcessId=16)
    host = NS(
        ClassName="ApplicationFrameWindow",
        NativeWindowHandle=7,
        ProcessId=4,
        GetChildren=lambda: [child],
    )
    monkeypatch.setattr(
        "taskdive.agents.app_controls._app_id",
        lambda pid: "Example!App" if pid == 16 else "Different!App",
    )
    assert _window_matches(Mock(), host, "Example", plan)
    child.ProcessId = 24
    assert not _window_matches(Mock(), host, "Example", plan)


def timer_control(parent, ident, name="", kind="Button", **patterns):
    node = NS(
        AutomationId=ident,
        Name=name,
        IsEnabled=True,
        IsPassword=False,
        IsOffscreen=False,
        ControlTypeName=kind + "Control",
        children=[],
        GetParentControl=lambda: parent,
        GetPattern=patterns.get,
    )
    node.GetChildren = lambda: node.children
    if parent:
        parent.children.append(node)
    return node


@pytest.mark.parametrize("failure", ["", "duration", "start"])
def test_clock_only_starts_its_own_verified_timer_once(monkeypatch, failure):
    root = timer_control(None, "Clock", kind="Window")
    monkeypatch.setattr(timers, "bind_controls", lambda *args: (root, None))
    timer_control(root, "TimerButton", select=NS(IsSelected=True))
    other = timer_control(root, "TimerViewGrid", "Other", kind="DataItem")
    other_start = Mock()
    timer_control(other, "TimerPlayPauseButton", "Start", invoke=other_start)
    form = timer_control(None, "EditFlyout", kind="Pane")
    form.GetParentControl = lambda: root
    add = Mock(side_effect=lambda: root.children.append(form))
    timer_control(root, "AddTimerButton", invoke=NS(Invoke=add))
    duration = NS(Value="00:00:00", IsReadOnly=False)
    duration.SetValue = lambda v: setattr(
        duration, "Value", v if failure != "duration" else "00:00:00"
    )
    timer_control(form, "DurationPicker", value=duration)
    name = NS(Value="", IsReadOnly=False)
    name.SetValue = lambda v: setattr(name, "Value", v)
    timer_control(form, "Name", "Timer name", "Edit", value=name)
    start = Mock()

    def save_timer():
        card = timer_control(root, "TimerViewGrid", name.Value, kind="DataItem")
        play = timer_control(
            card, "TimerPlayPauseButton", "Start", invoke=NS(Invoke=start)
        )
        if failure != "start":
            start.side_effect = lambda: setattr(play, "Name", "Pause")

    save = Mock(side_effect=save_timer)
    timer_control(form, "PrimaryButton", "Save", invoke=NS(Invoke=save))
    auto = NS(
        GetFocusedControl=lambda: form,
        ControlFromHandle=lambda hwnd: root,
        ControlsAreSame=lambda a, b: a is b,
        PatternId=NS(
            ValuePattern="value", SelectionItemPattern="select", InvokePattern="invoke"
        ),
    )

    def wait(fn, msg):
        if value := fn():
            return value
        raise DesktopError(msg)

    desktop = NS(check=Mock(), auto=auto, wait=wait, hwnd=12)
    req = timers.timer_request("Start a timer for 10 minutes")
    if failure:
        with pytest.raises(DesktopError):
            timers.start_timer(desktop, req)
    else:
        assert req.duration in timers.start_timer(desktop, req)
        assert duration.Value == "00:10:00"
    assert save.call_count == start.call_count == int(failure != "duration")
    other_start.Invoke.assert_not_called()


def test_natural_field_and_navigation_commands():
    from taskdive.agents.goals import goals, Goal

    assert desktop_steps("Set brightness to 42% in Studio", PIIEnclave()) == [
        InAppTask("Studio", "Set brightness to 42%")
    ]
    assert goals("Take me to Layout then make the theme dark then turn Snap off") == [
        Goal("Layout"),
        Goal("dark", "choice", "theme"),
        Goal("Snap", "off"),
    ]
    plan = desktop_steps(
        'Open Nimbus and create a new card titled "Release notes"', PIIEnclave()
    )[0]
    assert [(c.operation, c.label, c.value) for c in plan.controls] == [
        ("click", "New card", ""),
        ("fill", "Title", "Release notes"),
    ]
    with pytest.raises(RejectedCommand):
        desktop_steps(
            'Open Nimbus and create a new payment titled "Test"', PIIEnclave()
        )
