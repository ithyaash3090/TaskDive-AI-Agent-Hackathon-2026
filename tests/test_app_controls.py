"""Direct UI commands against simulated Windows accessibility trees."""

from types import SimpleNamespace
from unittest.mock import Mock
import pytest

from taskdive.agents.app_controls import ControlRequest, control_action, control_sequence, parse_control
from taskdive.agents.desktop_language import DesktopError, RejectedCommand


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
        auto=auto, wait=wait, check=Mock(), root=root, target=target,
        frame=Mock(), wait_for_change=Mock(),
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
    new.patterns["invoke"].Invoke.side_effect = lambda: desktop.root.children.append(second)
    controls = (parse_control("click New in Notes"), parse_control("click Next in Notes"))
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
