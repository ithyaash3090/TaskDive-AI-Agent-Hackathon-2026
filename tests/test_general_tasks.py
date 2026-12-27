"""Exercise new capabilities without launching real apps or saving a Clock timer."""

from io import BytesIO
from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest
from openpyxl import load_workbook
from pptx import Presentation

from taskdive.agents import appearance, app_controls, documents, timers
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
        return NS(
            NativeWindowHandle=613, ClassName="XLMAIN", Name=launch.call_args.args[0][1]
        )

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
@pytest.mark.parametrize("verbose", [False, True])
def test_clock_only_starts_its_own_verified_timer_once(monkeypatch, failure, verbose):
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
        label = f"Edit timer, {name.Value}, Not Started, 10 minutes 0 seconds"
        card = timer_control(root, "TimerViewGrid", label, kind="DataItem")
        play = timer_control(
            card,
            "TimerPlayPauseButton",
            "Timer paused, Start" if verbose else "Start",
            invoke=NS(Invoke=start),
        )
        if failure != "start":
            start.side_effect = lambda: setattr(
                play, "Name", "Timer running, Pause" if verbose else "Pause"
            )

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

    def wait(fn, msg, *args):
        for _ in range(4):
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


@pytest.mark.parametrize("hidden_card", [False, True])
def test_clock_scrolls_and_reacquires_recycled_timer(hidden_card):
    root = timer_control(None, "Clock", kind="Window")
    marker = "TaskDive 1234abcd"
    scroll = Mock()
    card = timer_control(root, "TimerViewGrid", marker, "DataItem", scroll=scroll)
    card.IsOffscreen = hidden_card
    timer_control(card, "TimerPlayPauseButton", "Start").IsOffscreen = True
    desktop = NS(auto=NS(PatternId=NS(ScrollItemPattern="scroll")))
    read = timers._timer_button(desktop, root, marker, Mock())
    assert read() is None
    assert read() is None
    scroll.ScrollIntoView.assert_called_once_with()
    root.children.clear()
    new = timer_control(root, "TimerViewGrid", marker, "DataItem")
    target = timer_control(new, "TimerPlayPauseButton", "Start")
    timer_control(root, "TimerViewGrid", marker + "2", "DataItem")
    assert read() is target
    timer_control(root, "TimerViewGrid", marker, "DataItem")
    with pytest.raises(DesktopError, match="Multiple"):
        read()


def checked_wait(fn, message, *args):
    for _ in range(3):
        if found := fn():
            return found
    raise DesktopError(message)


@pytest.mark.parametrize(
    "outcome", ["already", "committed", "unchanged", "open", "duplicate"]
)
def test_color_mode_requires_unique_option_and_committed_selection(
    monkeypatch, outcome
):
    root = timer_control(None, "Settings", kind="Window")
    monkeypatch.setattr(appearance, "_open_colors", lambda desktop: root)
    state = NS(ExpandCollapseState=0)
    state.Expand = Mock(side_effect=lambda: setattr(state, "ExpandCollapseState", 1))
    current = NS(Name="Light" if outcome == "already" else "Dark")
    combo = timer_control(
        root,
        "SystemSettings_Personalize_Color_ColorMode_ComboBox",
        kind="ComboBox",
        expand=state,
        selection=NS(GetSelection=lambda: [current]),
    )
    light = timer_control(combo, "", "Light", "ListItem")
    if outcome == "duplicate":
        timer_control(combo, "", "Light", "ListItem")

    def click(desktop, item, guard):
        guard()
        assert item is light
        if outcome != "unchanged":
            current.Name = item.Name
        if outcome != "open":
            state.ExpandCollapseState = 0

    perform = Mock(side_effect=click)
    monkeypatch.setattr(appearance, "_pointer_click", perform)
    auto = NS(
        ControlFromHandle=lambda hwnd: root,
        ControlsAreSame=lambda a, b: a is b,
        PatternId=NS(SelectionPattern="selection", ExpandCollapsePattern="expand"),
    )
    desktop = NS(auto=auto, hwnd=3, wait=checked_wait, check=Mock())
    cmd = "Open Settings and switch to light mode"
    request = desktop_steps(cmd, PIIEnclave())[0]
    assert request == appearance.ColorMode("Light")
    if outcome in {"already", "committed"}:
        assert "Light" in appearance.set_color_mode(desktop, request)
    else:
        with pytest.raises(DesktopError):
            appearance.set_color_mode(desktop, request)
    assert perform.call_count == int(outcome not in {"already", "duplicate"})


def test_office_modal_requires_matching_file_frame_and_process(tmp_path):
    path = tmp_path / "TaskDive-123.pptx"
    modal = NS(ClassName="NUIDialog", NativeWindowHandle=5, Name=path.name)
    frame = NS(
        ClassName="PPTFrameClass",
        NativeWindowHandle=12,
        Name=path.name + " - PowerPoint (Unlicensed Product)",
    )
    auto = NS(
        GetForegroundControl=lambda: modal,
        GetRootControl=lambda: NS(GetChildren=lambda: [frame]),
    )
    desktop = NS(
        auto=auto,
        check=Mock(),
        wait=checked_wait,
        identify=Mock(return_value="powerpoint"),
        hwnd=0,
    )
    assert "unlicensed" in documents._verify_open(desktop, "powerpoint", path)
    assert desktop.hwnd == 0
    desktop.identify.return_value = "excel"
    with pytest.raises(DesktopError, match="did not confirm"):
        documents._verify_open(desktop, "powerpoint", path)
    desktop.identify.return_value = "powerpoint"
    frame.Name = "TaskDive-1234.pptx - PowerPoint"
    with pytest.raises(DesktopError, match="did not confirm"):
        documents._verify_open(desktop, "powerpoint", path)


@pytest.mark.parametrize(
    "text", ["18% of 4500", "18 percent of 4500", "18 per cent of 4500"]
)
def test_percentage_calculation(text):
    command = "Calculate " + text
    steps = desktop_steps(command, PIIEnclave())
    assert steps[0].value == "18*4500/100"
    assert ScheduledCommand(command).plan(PIIEnclave()) == steps


@pytest.mark.parametrize(
    "command",
    [
        "In this app, change the theme to dark",
        "In this app, click Settings",
        'In this app, fill Title with "My Project"',
    ],
)
def test_current_app_requests_require_bound_window_and_scheduled_review(command):
    assert desktop_steps(command, PIIEnclave(), foreground=42)[0].hwnd == 42
    assert schedule_task(command) == (command, 2)


@pytest.mark.parametrize(
    "command,site,url",
    [
        (
            "Open Edge and search for TaskDive",
            "bing.com",
            "https://www.bing.com/search?q=TaskDive",
        ),
        (
            "Open Edge and search YouTube for TaskDive",
            "youtube.com",
            "https://www.youtube.com/results?search_query=TaskDive",
        ),
        (
            "Open Edge and search for TaskDive on Google",
            "google.com",
            "https://www.google.com/search?q=TaskDive",
        ),
    ],
)
def test_browser_search_checks_requested_destination(monkeypatch, command, site, url):
    req = desktop_steps(command, PIIEnclave())[0]
    plan = NS(
        url="https://www." + site, model_copy=lambda update: NS(url=update["args"][0])
    )
    resolve = Mock(return_value=plan)
    monkeypatch.setattr(app_controls, "_browser_page", resolve)
    value = NS(Value=url)
    doc = NS(IsOffscreen=False, GetValuePattern=lambda: value)

    def bind(desktop, plan, new_page, matches):
        assert new_page and plan.url == url and matches(url)
        assert not matches(url + "x") and not matches(url.replace(site, "invalid.com"))
        return doc

    monkeypatch.setattr(app_controls, "_bind_web", bind)
    desktop = NS(check=Mock())
    assert "search page" in app_controls.control_action(desktop, req)
    resolve.assert_called_once_with("edge", site)
    value.Value = "https://invalid.com"
    with pytest.raises(DesktopError, match="Website changed"):
        app_controls.control_action(desktop, req)


def test_browser_media_respects_player_and_browser():
    request = desktop_steps(
        "Open Edge and play relaxing music on YouTube", PIIEnclave()
    )[0]
    assert (request.app, request.browser, request.title) == (
        "YouTube",
        "edge",
        "relaxing music",
    )
