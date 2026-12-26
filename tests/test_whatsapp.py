"""Offline WhatsApp UIA fixtures. Never launch a browser or send real input."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from taskdive.agents import whatsapp as wa
from taskdive.agents.desktop_language import DesktopError, RejectedCommand


@pytest.mark.parametrize(
    "command,name,text",
    [
        ("send hi to alex lab in whatsap", "alex lab", "hi"),
        ("open WhatsApp and send Hi! to Sam", "Sam", "Hi!"),
        ('Please send "Come to lunch" to Jo S on WhatsApp', "Jo S", "Come to lunch"),
        ("Send नमस्ते to José via WhatsApp", "José", "नमस्ते"),
        ("Send {Enter} to Kim using WhatsApp", "Kim", "{Enter}"),
    ],
)
def test_literal_send(command, name, text):
    message = wa.parse_whatsapp(command)
    assert message == wa.WhatsAppMessage(name, text)
    assert name not in repr(message)
    assert text not in repr(message)


@pytest.mark.parametrize(
    "command",
    [
        "open whatsapp",
        "don't send hi to Alex on WhatsApp",
        "Open Notepad and type send hi to Alex on WhatsApp",
        "How do I send hello to Alex via WhatsApp?",
        "Send hi to Alex in Mail",
        "send a whatsapp message saying hello",
    ],
)
def test_no_direct_send(command):
    assert wa.parse_whatsapp(command) is None


@pytest.mark.parametrize(
    "command",
    [
        "send hi to Alex and Jo on WhatsApp",
        "send hi to them in WhatsApp",
        "send a letter to school to Jo via WhatsApp",
        "open whatsapp and send hello",
        "send hi to Alex then open Paint on WhatsApp",
        "send hi to A via WhatsApp",
    ],
)
def test_reject_ambiguous_commands(command):
    with pytest.raises(RejectedCommand):
        wa.parse_whatsapp(command)


def test_contact_qualifiers_are_independent_of_user_and_order():
    names = ["Asha Kumar", "Jo Smith 💫", "Asha Patel", "José S.", "Ashanti", "Kim"]
    assert wa.contact_index("ASHA P", names) == 2
    assert wa.contact_index("José", names) == 3
    assert wa.contact_index("jo sm", names) == 1
    assert wa.contact_index("Kim", names[::-1]) == 0
    with pytest.raises(DesktopError, match="Several"):
        wa.contact_index("asha", names)
    with pytest.raises(DesktopError, match="Several"):
        wa.contact_index("Kim", ["Kim", "Kim"])
    with pytest.raises(DesktopError, match="No matching"):
        wa.contact_index("sha", names)


class Node:
    def __init__(self, kind, name="", *children, role="", aid=""):
        self.ControlTypeName = kind + "Control"
        self.Name = name
        self.LocalizedControlType = role
        self.AutomationId = aid
        self.IsEnabled = True
        self.IsOffscreen = False
        self.HasKeyboardFocus = True
        self.children = list(children)
        for child in children:
            child.parent = self
        self.IsReadOnly = False
        self.Value = ""
        self.Invoke = Mock()

    def GetChildren(self):
        return self.children

    def GetParentControl(self):
        return self.parent

    def GetValuePattern(self):
        return self

    def SetValue(self, text):
        self.Value = text

    def GetInvokePattern(self):
        return self


class FakeDesktop:
    def __init__(self, monkeypatch, web):
        self.name = "Sam Taylor"
        self.search = Node("Edit", "Search name, number or @username")
        self.row = Node("DataItem", self.name)
        self.row.BoundingRectangle = SimpleNamespace(left=0, right=22, top=0, bottom=40)
        self.panel = Node("Group", "", Node("Text", "New chat"), self.search, self.row)
        self.start = Node("Button", "New chat")
        self.title = Node("Text", self.name)
        self.editor = Node("Edit", f"Type a message to {self.name}")
        self.editor.Value = "\n"
        self.send = Node("Button", "Send")
        self.footer = Node("Group", "", self.editor, role="footer")
        self.main = Node(
            "Group",
            "",
            Node("Group", "", self.title, role="header"),
            self.footer,
            aid="main",
        )
        self.site = Node("Document", "", self.start)
        self.site.Value = "https://web.whatsapp.com/"
        self.window = Node("Window", "", self.site)
        self.window.NativeWindowHandle = 517
        self.window.ProcessId = 42
        self.auto = SimpleNamespace(
            GetForegroundControl=lambda: self.window,
            GetProcesses=lambda _: [
                SimpleNamespace(
                    pid=42, exeName="chrome.exe" if web else "WhatsApp.Root.exe"
                )
            ],
            ControlsAreSame=lambda a, b: a is b,
            ControlFromPoint=lambda x, y: self.row,
            Click=Mock(side_effect=self.click),
        )
        self.cancel = Mock()
        self.check = Mock()
        self.start.Invoke.side_effect = lambda: self.site.children.append(self.panel)
        self.send.Invoke.side_effect = lambda: self.editor.SetValue("\n")
        self.type_text = Mock(side_effect=self.type_draft)
        monkeypatch.setattr(wa, "_win32_send_unicode_text", self.type_text)
        plan = SimpleNamespace(
            kind="browser_url" if web else "aumid",
            executable="chrome.exe" if web else "app",
        )
        self.resolve = Mock(return_value=plan)
        monkeypatch.setattr(wa.DesktopAppResolver, "resolve_launch_plan", self.resolve)
        monkeypatch.setattr(wa, "execute_launch_resolution", Mock())

    def click(self, x, y, waitTime):
        assert (x, y) == (11, 20)
        self.site.children = [self.main]

    def type_draft(self, text):
        self.editor.Value = text
        self.footer.children.append(self.send)
        return True

    def wait(self, condition, message, timeout=4):
        for _ in range(4):
            result = condition()
            if result:
                return result
        raise DesktopError(message)


@pytest.mark.parametrize("web", [True, False])
def test_direct_send_to_one_verified_contact(monkeypatch, web):
    d = FakeDesktop(monkeypatch, web)
    message = wa.parse_whatsapp(
        "send hi to Sam T on WhatsApp" + (" Web" if web else "")
    )
    assert wa.WhatsAppSender(d).send(message) == "Message submitted to WhatsApp"
    d.resolve.assert_called_once_with("whatsapp web" if web else "whatsapp")
    d.type_text.assert_called_once_with("hi")
    d.send.Invoke.assert_called_once_with()


@pytest.mark.parametrize(
    "reason",
    [
        "duplicate",
        "missing",
        "header",
        "composer",
        "draft",
        "site",
        "covered",
        "changed",
        "cancel",
        "focus",
        "offscreen",
    ],
)
def test_refuse_unverified_send(monkeypatch, reason):
    d = FakeDesktop(monkeypatch, False)
    if reason == "duplicate":
        d.panel.children.append(Node("DataItem", "Sam Cooper"))
    elif reason == "missing":
        d.row.Name = "Other"
    elif reason == "header":
        d.title.Name = "Other"
    elif reason == "composer":
        d.editor.Name = "Type a message to Other"
    elif reason == "draft":
        d.editor.Value = "unfinished draft"
    elif reason == "site":
        d.site.Value = "https://web.whatsapp.com.invalid/"
    elif reason == "covered":
        d.auto.ControlFromPoint = lambda *_: None
    elif reason == "offscreen":
        d.row.IsOffscreen = True
    else:

        def after_input(text):
            d.type_draft(text)
            if reason == "changed":
                d.editor.Value += "!"
            elif reason == "cancel":
                d.check.side_effect = DesktopError("Stopped.")
            elif reason == "focus":
                d.editor.HasKeyboardFocus = False
            return True

        d.type_text.side_effect = after_input
    with pytest.raises(DesktopError):
        wa.WhatsAppSender(d).send(wa.WhatsAppMessage("Sam", "hi"))
    d.send.Invoke.assert_not_called()
    if reason not in {"changed", "cancel", "focus"}:
        d.type_text.assert_not_called()


def test_no_second_attempt_if_send_unconfirmed(monkeypatch):
    d = FakeDesktop(monkeypatch, False)
    d.send.Invoke.side_effect = None
    with pytest.raises(DesktopError, match="unconfirmed"):
        wa.WhatsAppSender(d).send(wa.WhatsAppMessage("Sam", "hi"))
    d.send.Invoke.assert_called_once_with()
