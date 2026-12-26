"""Direct UI commands against simulated Windows accessibility trees."""

from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from taskdive.agents import app_controls
from taskdive.agents.app_controls import (
    ControlRequest,
    control_action,
    control_sequence,
    parse_control,
)
from taskdive.agents.desktop_language import DesktopError, RejectedCommand
from taskdive.agents.in_app import desktop_steps
from taskdive.agents.windows_desktop import GuardedInput
from taskdive.enclave import PIIEnclave


@pytest.mark.parametrize(
    "command,app,op,label,value",
    [
        ("In Paint, click Brushes", "Paint", "click", "Brushes", ""),
        ("Turn off Shuffle in Music", "Music", "turn off", "Shuffle", ""),
        ("Open Example App and click Play", "Example App", "click", "Play", ""),
        (
            "Could you select Library in Example App?",
            "Example App",
            "select",
            "Library",
            "",
        ),
        ('In Notes, type "Hello!" into Title', "Notes", "fill", "Title", "Hello!"),
        (
            'Set Subject to "Your invitation" in Mail',
            "Mail",
            "fill",
            "Subject",
            "Your invitation",
        ),
        ("search for summer in Photos", "Photos", "search", "Search", "summer"),
        ("in this app, go to Home", "this app", "open the", "Home", ""),
    ],
)
def test_parse_control(command, app, op, label, value):
    result = parse_control(command, foreground=12)
    assert result == ControlRequest(
        app, op, label, value, 12 if app == "this app" else None
    )


@pytest.mark.parametrize(
    "command",
    [
        "Open Notepad and type hello",
        "Open Calculator and perform 1+1",
        "open notepad and select all",
        "how do I click Buy in Music?",
        "don't click File in Paint",
        "voice call Sam on WhatsApp",
    ],
)
def test_existing_commands_and_non_requests_not_treated_as_clicks(command):
    assert parse_control(command) is None


def node(kind="Button", name="Save"):
    control = SimpleNamespace(
        IsOffscreen=False,
        IsEnabled=True,
        ControlTypeName=kind + "Control",
        Name=name,
        GetChildren=lambda: [],
        IsPassword=False,
    )
    control.patterns = {}
    control.GetPattern = control.patterns.get
    return control


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    monkeypatch.setenv("TASKDIVE_STATE_DIR", str(tmp_path))
    target = node()
    root = node("Window", "Notes")
    root.NativeWindowHandle = 83
    root.ProcessId = 224
    root.children = [target]
    root.GetChildren = lambda: root.children
    auto = SimpleNamespace(
        GetForegroundControl=lambda: root,
        GetProcesses=lambda _: [SimpleNamespace(pid=224, exeName="Notes.exe")],
        ControlFromHandle=lambda _: root,
        ControlsAreSame=lambda x, y: x is y,
        PatternId=SimpleNamespace(
            InvokePattern="invoke",
            ValuePattern="value",
            TogglePattern="toggle",
            SelectionItemPattern="select",
            ExpandCollapsePattern="expand",
        ),
    )

    def wait(predicate, message, *args):
        result = predicate()
        if not result:
            raise DesktopError(message)
        return result

    return SimpleNamespace(
        auto=auto,
        wait=wait,
        check=Mock(),
        root=root,
        target=target,
        frame=Mock(),
        wait_for_change=Mock(),
    )


def test_invoke_only_once_and_refuse_duplicate(desktop):
    invoke = Mock()
    desktop.target.patterns["invoke"] = invoke
    command = parse_control("click Save in Notes")
    control_action(desktop, command)
    desktop.root.children.append(node())
    with pytest.raises(DesktopError, match="Multiple"):
        control_action(desktop, command)
    invoke.Invoke.assert_called_once_with()


def test_current_window_never_retargets(desktop):
    with pytest.raises(RejectedCommand):
        parse_control("click Save in this app")
    desktop.check.side_effect = DesktopError("focus changed")
    with pytest.raises(DesktopError, match="focus"):
        control_action(desktop, parse_control("click Save in this app", foreground=83))


def test_toggle_idempotent(desktop):
    toggle = SimpleNamespace(ToggleState=0)
    toggle.Toggle = Mock(side_effect=lambda: setattr(toggle, "ToggleState", 1))
    desktop.target.patterns["toggle"] = toggle
    for _ in range(2):
        control_action(desktop, parse_control("enable Save in Notes"))
    toggle.Toggle.assert_called_once_with()


def test_fill_empty_field_once_and_skip_passwords(desktop):
    field = node("Edit", "Title")
    desktop.root.children = [field]
    value = SimpleNamespace(IsReadOnly=False, Value="")
    value.SetValue = Mock(side_effect=lambda x: setattr(value, "Value", x))
    field.patterns["value"] = value
    req = parse_control('In Notes, fill Title with "hi"')
    field.IsPassword = True
    with pytest.raises(DesktopError, match="Password"):
        control_action(desktop, req)
    field.IsPassword = False
    control_action(desktop, req)
    assert value.Value == "hi"
    with pytest.raises(DesktopError, match="empty"):
        control_action(desktop, req)
    value.SetValue.assert_called_once_with("hi")


def test_requery_after_first_control_and_stop_when_result_unverified(desktop):
    new, second = desktop.target, node(name="Next")
    new.Name = "New"
    new.patterns["invoke"] = Mock()
    second.patterns["invoke"] = Mock()
    new.patterns["invoke"].Invoke.side_effect = lambda: desktop.root.children.append(
        second
    )
    controls = (
        parse_control("click New in Notes"),
        parse_control("click Next in Notes"),
    )
    control_sequence(desktop, controls)
    new.patterns["invoke"].Invoke.assert_called_once()
    second.patterns["invoke"].Invoke.assert_called_once()
    desktop.wait_for_change.side_effect = DesktopError("no change")
    with pytest.raises(DesktopError, match="no change"):
        control_sequence(desktop, controls)
    second.patterns["invoke"].Invoke.assert_called_once()


def test_search_submits_only_in_the_verified_field(desktop):
    field = node("Edit", "Search")
    desktop.root.children = [field]
    value = SimpleNamespace(IsReadOnly=False, Value="")
    value.SetValue = lambda text: setattr(value, "Value", text)
    field.patterns["value"] = value
    field.HasKeyboardFocus = False
    field.SetFocus = Mock()
    desktop.auto.SendKeys = Mock()
    request = parse_control("Search for summer in Notes")
    with pytest.raises(DesktopError, match="focus"):
        control_action(desktop, request)
    desktop.auto.SendKeys.assert_not_called()
    field.HasKeyboardFocus = True
    value.Value = ""
    control_action(desktop, request)
    desktop.auto.SendKeys.assert_called_once_with("{Enter}", waitTime=0.05)
    desktop.wait_for_change.assert_called_once()


def test_open_matching_result_after_search(desktop):
    steps = desktop_steps("Open Notes and search for Summer then open it", PIIEnclave())
    search, followup = steps[0].controls
    assert search.value == followup.label == "Summer"
    result = node("Hyperlink", "Summer")
    invoke = Mock()
    result.patterns["invoke"] = invoke
    desktop.root.children = [
        node(
            "Text",
            "Heading",
        ),
        node(name="Summer"),
    ]
    desktop.root.children[0].GetChildren = lambda: [result]
    control_action(desktop, followup)
    invoke.Invoke.assert_called_once()


def test_pointer_uses_verified_side_when_badge_covers_center(desktop):
    target = desktop.target
    target.BoundingRectangle = SimpleNamespace(left=10, right=90, top=15, bottom=35)
    desktop.input = GuardedInput(desktop.check)
    desktop.input._pag = Mock()
    badge = node(name="Badge")
    desktop.auto.ControlFromPoint = lambda x, y: badge if x == 50 else target
    assert control_action(desktop, parse_control("click Save in Notes")) == "Control clicked"
    desktop.input._pag.click.assert_called_once_with(x=30, y=25, button="left", clicks=1)


@pytest.mark.parametrize("covered", [True, False])
def test_pointer_fallback_rechecks_target_after_moving(desktop, covered):
    target = desktop.target
    target.Name = "Library"
    target.BoundingRectangle = SimpleNamespace(left=10, right=90, top=15, bottom=35)
    desktop.input = GuardedInput(desktop.check)
    desktop.input._pag = Mock()
    text = node("Text", "Library")
    text.GetParentControl = lambda: target
    desktop.auto.ControlFromPoint = Mock(
        side_effect=[text, node(name="Other") if covered else text]
    )
    request = parse_control("click Library in Notes")
    if covered:
        with pytest.raises(DesktopError, match="covers"):
            control_action(desktop, request)
        desktop.input._pag.click.assert_not_called()
    else:
        assert control_action(desktop, request) == "Control clicked"
        desktop.input._pag.click.assert_called_once_with(
            x=50, y=25, button="left", clicks=1
        )
    assert desktop.input.verify_point is None


def test_stale_heading_retried_before_dispatch(desktop):
    stale = Exception("Replaced")
    stale.hresult = -2147220991
    invoke = Mock()
    desktop.target.patterns["invoke"] = invoke
    desktop.root.GetChildren = Mock(side_effect=[stale, [desktop.target]])
    desktop.wait = lambda predicate, *_: predicate() or predicate()
    control_action(desktop, parse_control("click Save in Notes"))
    invoke.Invoke.assert_called_once()


def test_scoped_action_in_unknown_foreground_app(desktop):
    left = node("Group", "Draft")
    right = node("Pane", "Published panel")
    other = node()
    other.patterns["invoke"] = Mock()
    desktop.target.patterns["invoke"] = Mock()
    left.GetChildren = lambda: [other]
    right.GetChildren = lambda: [desktop.target]
    desktop.root.children = [left, right]
    req = parse_control("Click Save in the Published panel", foreground=83)
    assert req.hwnd == 83 and req.panel == "Published"
    control_action(desktop, req)
    desktop.target.patterns["invoke"].Invoke.assert_called_once()
    other.patterns["invoke"].Invoke.assert_not_called()
    with pytest.raises(DesktopError, match="Multiple"):
        control_action(desktop, parse_control("click Save", foreground=83))
    with pytest.raises(DesktopError, match="visible"):
        control_action(desktop, parse_control("In Notes, click Save in Missing pane"))


def test_panel_commands_reach_controller_without_becoming_app_names():
    from taskdive.agents.in_app import desktop_steps
    from taskdive.enclave import PIIEnclave

    for command, label, panel in (
        ('In the Details panel, fill Title with "Trip notes"', "Title", "Details"),
        ("Enable Show grid in Draft panel", "Show grid", "Draft"),
    ):
        step, = desktop_steps(command, PIIEnclave(), foreground=83)
        assert (step.hwnd, step.label, step.panel) == (83, label, panel)


def test_tab_navigation_rescans_panel_and_verifies_selection(desktop):
    tab = node("TabItem", "Display")
    panel = node("Group", "Colors")
    panel.GetChildren = lambda: [desktop.target]
    selection = SimpleNamespace(IsSelected=False)
    tab.patterns["select"] = selection
    desktop.root.children = [tab]
    desktop.target.patterns["invoke"] = Mock()
    request = parse_control("In Notes, select Display tab then click Save in Colors panel")
    selection.Select = Mock()
    with pytest.raises(DesktopError, match="Tab did not open"):
        control_action(desktop, request)
    desktop.target.patterns["invoke"].Invoke.assert_not_called()

    def open_tab():
        selection.IsSelected = True
        desktop.root.children.append(panel)

    selection.Select.side_effect = open_tab
    control_action(desktop, request)
    desktop.target.patterns["invoke"].Invoke.assert_called_once()


def test_scoped_action_refuses_replaced_control(desktop):
    panel = node("Group", "Draft")
    panel.GetChildren = Mock(side_effect=[[desktop.target], [node()]])
    desktop.root.children = [panel]
    desktop.target.patterns["invoke"] = Mock()
    with pytest.raises(DesktopError, match="panel changed"):
        control_action(desktop, parse_control("In Draft panel, click Save", foreground=83))
    desktop.target.patterns["invoke"].Invoke.assert_not_called()


def test_ignore_detached_chromium_renderer():
    old = node("Document", "Old")
    current = node("Document", "Current")
    old.GetValuePattern = lambda: SimpleNamespace(Value="https://example.com/old")
    current.GetValuePattern = lambda: SimpleNamespace(Value="https://example.com/new")
    view = node("Pane", "")
    view.ClassName = "BrowserRootView"
    view.GetChildren = lambda: [current]
    window = node("Window", "")
    window.GetChildren = lambda: [old, view]
    assert app_controls._document(window, "example.com") is current
    current.IsOffscreen = True
    assert app_controls._document(window, "example.com") is None


@pytest.mark.parametrize("scenario", ["unique", "duplicate", "switched", "wrong query"])
def test_only_focus_unique_search_if_user_stayed_put(desktop, monkeypatch, scenario):
    auto = desktop.auto
    browser = node("Window", "")
    browser.ProcessId = 44
    browser.NativeWindowHandle = 42
    current = desktop.root
    doc = node("Document", "Result")
    url = "https://example.com/search?q=one"
    doc.GetValuePattern = lambda: SimpleNamespace(
        Value=url if scenario != "wrong query" else "https://example.com/search?q=other"
    )
    browser.GetChildren = lambda: [doc]

    def focus():
        nonlocal current
        current = browser

    browser.SetFocus = Mock(side_effect=focus)
    auto.GetProcesses = lambda _: [SimpleNamespace(pid=44, exeName="chrome.exe")]
    auto.GetForegroundWindow = lambda: current.NativeWindowHandle
    auto.GetForegroundControl = lambda: current
    windows = [browser, browser] if scenario == "duplicate" else [browser]
    auto.GetRootControl = lambda: SimpleNamespace(GetChildren=lambda: windows)

    def launch(plan):
        nonlocal current
        if scenario == "switched":
            current = SimpleNamespace(NativeWindowHandle=90, ProcessId=45)

    monkeypatch.setattr(app_controls, "execute_launch_resolution", launch)
    monkeypatch.setattr(
        app_controls, "time", SimpleNamespace(monotonic=Mock(side_effect=range(15)))
    )

    def wait(predicate, message, timeout):
        for _ in range(3):
            if result := predicate():
                return result
        raise DesktopError(message)

    desktop.wait = wait
    plan = SimpleNamespace(url=url, executable="chrome.exe")

    def bind():
        return app_controls._bind_web(
            desktop, plan, new_page=True, matches=lambda v: v == url
        )

    if scenario == "unique":
        assert bind() is doc
        browser.SetFocus.assert_called_once()
    else:
        with pytest.raises(DesktopError):
            bind()
        browser.SetFocus.assert_not_called()
