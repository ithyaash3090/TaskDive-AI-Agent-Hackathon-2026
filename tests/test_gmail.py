"""A simulated compose window. These tests never contact a mail provider."""

from types import SimpleNamespace as NS
from unittest.mock import Mock

import pytest

from taskdive.agents import gmail
from taskdive.agents.desktop_language import DesktopError, RejectedCommand
from taskdive.agents.gmail import GmailMessage, GmailSender, parse_gmail
from taskdive.agents.in_app import desktop_steps
from taskdive.agents.windows_desktop import WindowsDesktop
from taskdive.enclave import PIIEnclave


@pytest.mark.parametrize(
    ("command", "text", "subject"),
    [
        ("open gmail and send hi to a.b+test@example.com", "hi", ""),
        ("please send Hi! to a.b+test@example.com via Gmail", "Hi!", ""),
        (
            "in Gmail, send an email to a.b+test@example.com saying good morning",
            "good morning",
            "",
        ),
        (
            'open gmail and send "go to lunch" to a.b+test@example.com with subject "Today"',
            "go to lunch",
            "Today",
        ),
        ("Email to a.b+test@example.com saying Hi 🙂 using Gmail", "Hi 🙂", ""),
    ],
)
def test_direct_route(command, text, subject):
    steps = desktop_steps(command, PIIEnclave())
    assert steps == [GmailMessage("a.b+test@example.com", text, subject)]
    assert "example.com" not in repr(steps)


@pytest.mark.parametrize(
    "task",
    [
        "send hi to Alex",
        "send hi to a@b",
        "send hi to bob@example.com and alice@example.com",
        "send hi to first@example.com then send bye to other@example.com",
        "send hi to first@example.com\nBcc: other@example.com",
        "send hi to x..y@example.com",
        "send hi to test@bad-.com",
        "send an email to x@example.com",
        'send "" to x@example.com',
        "do not send hi to someone@example.com",
        "send hi to x@example.com then click Send",
        'send hi to x@example.com with subject " "',
    ],
)
def test_incomplete_or_ambiguous_gmail_send_does_not_launch(task):
    with pytest.raises(RejectedCommand):
        desktop_steps("open Gmail and " + task, PIIEnclave())


@pytest.mark.parametrize(
    "text",
    [
        "Open Gmail",
        "open Gmail and search for email",
        "send hi to Alex on WhatsApp",
        "send hi to bob@example.com",
        "open Notepad and type open gmail and send hi to bob@example.com",
        "open outlook and send hi to x@example.com",
    ],
)
def test_other_commands_do_not_authorize_gmail(text):
    assert parse_gmail(text) is None


class Node:
    def __init__(self, kind, name="", *children):
        self.ControlTypeName = kind + "Control"
        self.Name = name
        self.IsOffscreen = False
        self.IsEnabled = True
        self.HasKeyboardFocus = False
        self.children = list(children)
        for child in children:
            child.parent = self
        self.value = NS(Value="", IsReadOnly=False)
        self.value.SetValue = Mock(
            side_effect=lambda s: setattr(self.value, "Value", s)
        )
        self.invoke = NS(Invoke=Mock())
        self.SetFocus = Mock(
            side_effect=lambda: setattr(self, "HasKeyboardFocus", True)
        )

    def GetChildren(self):
        return self.children

    def GetParentControl(self):
        return self.parent

    def GetValuePattern(self):
        return self.value

    def GetPattern(self, kind):
        return {"value": self.value, "invoke": self.invoke}.get(kind)


@pytest.fixture
def app(monkeypatch):
    to = Node("ComboBox", "To recipients")
    recipients = Node("Group", "", to)
    subject = Node("Edit", "Subject")
    body = Node("Edit", "Message Body")
    body.value.Value = "\n"
    send = Node("Button", "Send \u202a(Ctrl-Enter)\u202c")
    other = Node("Button", "More send options")
    row = Node("Group", "", recipients, Node("Group", "", subject))
    page = Node("Document", "", row, body, send, other)
    window = Node("Window", "", page)

    def commit():
        subject.HasKeyboardFocus = True
        recipients.children = [Node("Text", to.value.Value)]

    subject.SetFocus.side_effect = commit
    send.invoke.Invoke.side_effect = lambda: setattr(
        page, "children", [Node("Text", "Message sent.")]
    )

    def wait(fn, reason, *args):
        for _ in range(3):
            value = fn()
            if value:
                return value
        raise DesktopError(reason)

    auto = NS(
        PatternId=NS(ValuePattern="value", InvokePattern="invoke"),
        ControlFromHandle=lambda hwnd: window,
        ControlsAreSame=lambda a, b: a is b,
    )
    desktop = NS(auto=auto, hwnd=10, wait=wait, check=Mock())
    resolver = Mock()
    monkeypatch.setattr(gmail, "DesktopAppResolver", lambda: resolver)
    plan = resolver.resolve_launch_plan.return_value
    plan.kind = "browser_url"
    plan.url = "https://mail.google.com"

    def bind(desktop, plan, *, new_page, matches):
        assert new_page
        url = resolver.resolve_launch_plan.return_value.model_copy.call_args.kwargs[
            "update"
        ]["args"][0]
        assert "example.com" not in url and "private" not in url
        page.value.Value = url.replace("mail/?view=cm&", "mail/u/0/?")
        assert matches(page.value.Value)
        assert not matches(page.value.Value.replace("mail.google.com", "example.org"))
        return page

    monkeypatch.setattr(gmail, "_bind_web", bind)
    return NS(
        desktop=desktop,
        window=window,
        page=page,
        recipients=recipients,
        to=to,
        subject=subject,
        body=body,
        send=send,
        other=other,
        plan=plan,
        message=GmailMessage("test@example.com", "private hello", "private topic"),
    )


def test_one_verified_send(app):
    result = WindowsDesktop.perform(app.desktop, app.message)
    assert result == "Gmail confirmed the message was sent"
    app.send.invoke.Invoke.assert_called_once_with()
    app.other.invoke.Invoke.assert_not_called()
    assert app.subject.value.Value == "private topic"
    assert app.body.value.Value == "private hello"
    assert app.to.value.Value == "test@example.com"


def test_wrong_catalog_destination_cannot_launch(app):
    app.plan.url = "https://mail.google.com.example.org"
    with pytest.raises(DesktopError, match="destination"):
        GmailSender(app.desktop).send(app.message)
    app.plan.model_copy.assert_not_called()


@pytest.mark.parametrize(
    "change",
    [
        "extra",
        "wrong",
        "other page",
        "focus",
        "body",
        "subject",
        "hidden",
        "duplicate",
        "prior success",
        "attachment",
    ],
)
def test_before_send_rechecks_every_field_and_destination(app, change):
    sender = GmailSender(app.desktop)
    prepare = sender.prepare

    def changed(message):
        prepare(message)
        if change == "extra":
            app.recipients.children.append(Node("Text", "someone@example.com"))
        elif change == "wrong":
            app.recipients.children[0].Name = "wrong@example.com"
        elif change == "other page":
            app.page.value.Value = "https://mail.google.com/mail/u/0/#inbox"
        elif change == "focus":
            app.body.HasKeyboardFocus = False
        elif change == "body":
            app.body.value.Value = "different"
        elif change == "subject":
            app.subject.value.Value = "changed"
        elif change == "hidden":
            app.send.IsOffscreen = True
        elif change == "duplicate":
            app.page.children.append(Node("Button", "Send"))
        elif change == "prior success":
            app.page.children.append(Node("Text", "Message sent. Undo"))
        elif change == "attachment":
            app.page.children.append(Node("Button", "Remove attachment"))

    sender.prepare = changed
    with pytest.raises(DesktopError):
        sender.send(app.message)
    app.send.invoke.Invoke.assert_not_called()


def test_no_overwrite_of_existing_drafts_or_signature(app):
    app.body.value.Value = "existing"
    with pytest.raises(DesktopError, match="empty"):
        GmailSender(app.desktop).send(app.message)
    app.body.value.SetValue.assert_not_called()
    app.to.value.SetValue.assert_not_called()
    app.send.invoke.Invoke.assert_not_called()


@pytest.mark.parametrize("outcome", ["timeout", "exception", "closed", "rejected"])
def test_uncertain_delivery_never_retries(app, outcome):
    def action():
        if outcome == "exception":
            raise RuntimeError("connection lost")
        if outcome == "closed":
            app.window.children = []
        return outcome != "rejected"

    app.send.invoke.Invoke.side_effect = action
    with pytest.raises(DesktopError, match="Sent folder"):
        GmailSender(app.desktop).send(app.message)
    app.send.invoke.Invoke.assert_called_once()
