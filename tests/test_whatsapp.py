"""Offline WhatsApp UIA fixtures. Never launch a browser or send real input."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from taskdive.agents import whatsapp as wa
from taskdive.agents.desktop_language import DesktopError, RejectedCommand
from taskdive.agents.whatsapp_actions import (
    WhatsAppAction,
    WhatsAppController,
    parse_whatsapp_action,
)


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
    "phrase",
    [
        "open whatsapp and send hi to the Blue Team Lab group",
        "send hi in Blue Team Lab on WhatsApp",
        "send hi in group Blue Team Lab via WhatsApp",
        "send hi to the WhatsApp group Blue Team Lab",
        'send "hi" to group Blue Team Lab on WhatsApp',
    ],
)
def test_group_wording(phrase):
    assert wa.parse_whatsapp(phrase) == wa.WhatsAppMessage(
        "Blue Team Lab", "hi", group=True
    )


def test_group_and_message_literals_are_separate():
    assert wa.parse_whatsapp(
        "send see you in class to Jo on WhatsApp"
    ) == wa.WhatsAppMessage("Jo", "see you in class")
    with pytest.raises(RejectedCommand):
        wa.parse_whatsapp("send hi to the group on WhatsApp")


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

    def GetPattern(self, pattern):
        return self if pattern == "invoke" else None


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


@pytest.mark.parametrize(
    "phrase,action,contact",
    [
        ("Delete the last text sent to Jo S in WhatsApp", "delete_everyone", "Jo S"),
        (
            "unsend the last message I sent to Jo S on WhatsApp",
            "delete_everyone",
            "Jo S",
        ),
        ("delete my last text to Jo S on WhatsApp for me", "delete_me", "Jo S"),
        (
            "open WhatsApp and delete my last message to Jo S for everyone",
            "delete_everyone",
            "Jo S",
        ),
        ("open WhatsApp and video call Jo S", "video", "Jo S"),
        ("could you make a WhatsApp video call to Jo S?", "video", "Jo S"),
        ("voice call Jo S on Whatsap", "voice", "Jo S"),
        ("call Jo S on WhatsApp", "voice", "Jo S"),
        ("check WhatsApp status", "Status", ""),
        ("check Jo S's WhatsApp status", "view_status", "Jo S"),
        ("show status of Jo S on WhatsApp", "view_status", "Jo S"),
        ("archive my chat with Jo S on WhatsApp", "archive", "Jo S"),
        ("unarchive Jo S on WhatsApp", "unarchive", "Jo S"),
        ("mark Jo S's chat as unread on WhatsApp", "mark_unread", "Jo S"),
        ("mark chat with Jo S as read in WhatsApp", "mark_read", "Jo S"),
        ("pin Jo S on WhatsApp", "pin", "Jo S"),
        ("unpin Jo S on WhatsApp", "unpin", "Jo S"),
        ("show WhatsApp call history", "Calls", ""),
        ("view archived chats on WhatsApp", "Archived", ""),
        ("open Jo S chat on WhatsApp", "chat", "Jo S"),
        ("cut the whatsapp call", "end_call", ""),
        ("end the call on WhatsApp", "end_call", ""),
        ("hang up whatsapp call", "end_call", ""),
        ("cut the call", "end_call", ""),
        ("end call", "end_call", ""),
        ("decline the call on WhatsApp", "decline_call", ""),
    ],
)
def test_whatsapp_action_phrases(phrase, action, contact):
    assert parse_whatsapp_action(phrase) == WhatsAppAction(action, contact)


@pytest.mark.parametrize(
    "phrase",
    [
        "Do not call Jo on WhatsApp",
        "Can I delete my last text to Jo on WhatsApp?",
        "Delete chat with Jo on WhatsApp",
        "delete the last text from Jo on WhatsApp",
        "voice call Jo and Sam on WhatsApp",
        "call him on WhatsApp",
        "delete my last message to them on WhatsApp",
        "call Jo if she is online on WhatsApp",
    ],
)
def test_reject_unsafe_whatsapp_commands(phrase):
    with pytest.raises(RejectedCommand):
        parse_whatsapp_action(phrase)


def walk_nodes(root, maxDepth, includeTop=False):
    if includeTop:
        yield root, 0
    if maxDepth:
        for child in root.GetChildren():
            yield child, 1
            for node, level in walk_nodes(child, maxDepth - 1):
                yield node, level + 1


def chat_row(name):
    label = Node("Group", "", Node("Text", name))
    cell = Node("DataItem", "", label)
    row = Node("DataItem", "", Node("Group", "", cell), role="row")
    row.BoundingRectangle = SimpleNamespace(left=80, top=300, right=540, bottom=390)
    return row


@pytest.fixture
def chat_list(monkeypatch):
    d = FakeDesktop(monkeypatch, False)
    d.name = d.title.Name = "Blue Team Lab"
    d.editor.Name = "Type a message to group Blue Team Lab"
    d.auto.WalkControl = walk_nodes
    d.auto.GetForegroundWindow = lambda: d.hwnd
    d.auto.PatternId = SimpleNamespace(
        TogglePattern="toggle", InvokePattern="invoke", ExpandCollapsePattern="expand"
    )
    d.chat_search = Node("Edit", "Search or start a new chat")
    d.chats = Node("Button", "Chats")
    d.chats.GetPattern = lambda pattern: SimpleNamespace(ToggleState=1)
    title = Node(
        "Group",
        "",
        *(Node("Text", token) for token in ("Blue", " ", "Team", " ", "Lab")),
    )
    cell = Node(
        "DataItem",
        "",
        Node("Text", "unread"),
        title,
        Node("Group", "", Node("Text", "today")),
    )
    d.focus = Node("DataItem", "", Node("Group", "", cell))
    d.match = Node("DataItem", "", d.focus, role="row")
    d.match.BoundingRectangle = SimpleNamespace(left=80, top=300, right=540, bottom=390)
    d.grid = Node(
        "DataGrid",
        "Search results",
        Node("DataItem", "", Node("Text", "Chats", role="heading"), role="row"),
        d.match,
        Node("DataItem", "", Node("Text", "Messages", role="heading"), role="row"),
        chat_row(d.name),
    )
    side = Node("Group", "", d.grid, aid="pane-side")
    side.parent = d.site
    d.site.children.extend([d.chats, d.chat_search, side])
    d.auto.ControlFromPoint = Mock(return_value=d.site)
    d.auto.SendKeys = Mock()

    def open_chat(*args, **kwargs):
        assert d.chat_search.Value
        d.site.children.append(d.main)

    d.auto.Click = Mock(side_effect=open_chat)
    return d


def test_normal_send_prefers_existing_group_to_contact_picker(chat_list):
    from taskdive.agents.in_app import desktop_steps
    from taskdive.enclave import PIIEnclave

    d = chat_list
    (request,) = desktop_steps(
        "open whatsapp and send hi to blue team lab", PIIEnclave()
    )
    assert request == wa.WhatsAppMessage("blue team lab", "hi")
    wa.WhatsAppSender(d).send(request)
    d.start.Invoke.assert_not_called()
    d.auto.Click.assert_called_once_with(287, 330, waitTime=0.15)
    d.auto.SendKeys.assert_not_called()
    d.type_text.assert_called_once_with("hi")
    d.send.Invoke.assert_called_once()
    assert d.chat_search.Value == ""


@pytest.mark.parametrize("second", ["Samson Jones", "Sam Cooper"])
def test_whole_first_name_must_be_unique(chat_list, second):
    d = chat_list
    d.title.Name = "Sam Taylor"
    d.editor.Name = "Type a message to Sam Taylor"

    row = chat_row(d.title.Name)
    row.parent = d.grid
    d.grid.children[1:2] = [chat_row(second), row]
    d.auto.ControlFromPoint.return_value = row.children[0]
    request = wa.parse_whatsapp("open whatsapp and send hi to sam")
    if second == "Sam Cooper":
        with pytest.raises(DesktopError, match="Multiple"):
            wa.WhatsAppSender(d).send(request)
        d.auto.Click.assert_not_called()
        d.type_text.assert_not_called()
        d.send.Invoke.assert_not_called()
    else:
        wa.WhatsAppSender(d).send(request)
        d.type_text.assert_called_once_with("hi")
        d.send.Invoke.assert_called_once()
    d.start.Invoke.assert_not_called()


def test_partial_contact_name_cannot_send_to_group(chat_list):
    d = chat_list
    with pytest.raises(DesktopError, match="recipient"):
        wa.WhatsAppSender(d).send(wa.WhatsAppMessage("Blue", "hi"))
    d.type_text.assert_not_called()
    d.send.Invoke.assert_not_called()


def test_explicit_group_cannot_send_to_contact(chat_list):
    d = chat_list
    d.chat_search.Name = "Search group chats"
    d.editor.Name = f"Type a message to {d.name}"
    with pytest.raises(DesktopError, match="recipient"):
        wa.WhatsAppSender(d).send(wa.WhatsAppMessage(d.name, "hi", group=True))
    d.type_text.assert_not_called()
    d.send.Invoke.assert_not_called()


def test_recover_from_new_chat_picker(chat_list):
    d = chat_list
    back = Node("Button", "Back")
    overlay = Node("Group", "", back, Node("Text", "New chat"), d.search)
    d.site.children.remove(d.chat_search)
    d.site.children.append(overlay)

    def leave():
        d.site.children.remove(overlay)
        d.site.children.extend([Node("Button", "All"), d.chat_search])

    back.Invoke.side_effect = leave
    wa.WhatsAppSender(d).send(wa.WhatsAppMessage(d.name, "hi"))
    back.Invoke.assert_called_once()
    d.start.Invoke.assert_not_called()
    d.send.Invoke.assert_called_once()


def test_partial_contact_still_uses_picker_after_chats(chat_list, monkeypatch):
    d = chat_list
    sender = wa.WhatsAppSender(d)
    sender.document = d.site
    sender._select = Mock(return_value="Alex Smith")
    monkeypatch.setattr(
        wa, "time", SimpleNamespace(monotonic=Mock(side_effect=[0, 1, 2]))
    )
    assert sender._message_target(wa.WhatsAppMessage("Alex S", "hi")) == "Alex Smith"
    sender._select.assert_called_once_with("Alex S")
    d.auto.SendKeys.assert_not_called()
    assert not d.chat_search.Value


def test_explicit_group_uses_overflow_filter(chat_list):
    d = chat_list
    more = Node("Button", "More lists")
    groups = Node("CheckBox", "Groups")
    expanded = SimpleNamespace(
        ExpandCollapseState=0,
        Expand=Mock(side_effect=lambda: d.site.children.append(groups)),
    )
    more.GetPattern = lambda _: expanded
    toggle = SimpleNamespace(
        ToggleState=0,
        Toggle=Mock(
            side_effect=lambda: setattr(d.chat_search, "Name", "Search group chats")
        ),
    )
    groups.GetPattern = lambda _: toggle
    d.site.children.append(more)
    wa.WhatsAppSender(d).send(wa.WhatsAppMessage(d.name, "hi", group=True))
    expanded.Expand.assert_called_once()
    toggle.Toggle.assert_called_once()
    d.send.Invoke.assert_called_once()
    d.start.Invoke.assert_not_called()


@pytest.mark.parametrize(
    "issue",
    [
        "duplicate",
        "covered",
        "other row",
        "no conversation",
        "row replaced",
        "changed search",
        "wrong header",
        "draft",
    ],
)
def test_group_lookup_stops_on_change(chat_list, issue):
    d = chat_list
    if issue == "duplicate":
        d.grid.children.insert(1, d.match)
    elif issue == "covered":
        d.auto.ControlFromPoint.return_value = Node("Button", "overlay")
    elif issue == "other row":
        d.auto.ControlFromPoint.return_value = d.grid.children[-1]
    elif issue == "no conversation":
        d.auto.Click.side_effect = None
    elif issue == "row replaced":
        d.auto.ControlFromPoint.side_effect = lambda *_: d.grid.children.pop(1)
    elif issue == "changed search":
        d.auto.ControlFromPoint.side_effect = lambda *_: d.chat_search.SetValue(
            "other query"
        )
    elif issue == "wrong header":
        d.title.Name = "Other"
    else:
        d.editor.Value = "private draft"
    with pytest.raises(DesktopError):
        wa.WhatsAppSender(d).send(wa.WhatsAppMessage(d.name, "hi"))
    if issue == "changed search":
        assert d.chat_search.Value == "other query"
    d.type_text.assert_not_called()
    d.send.Invoke.assert_not_called()
    d.start.Invoke.assert_not_called()


def test_group_search_never_falls_back_to_contact_or_messages(chat_list, monkeypatch):
    d = chat_list
    d.grid.children.pop(1)
    d.chat_search.Name = "Search group chats"
    sender = wa.WhatsAppSender(d)
    sender._select = Mock()
    monkeypatch.setattr(
        wa, "time", SimpleNamespace(monotonic=Mock(side_effect=[0, 1, 2, 5]))
    )
    with pytest.raises(DesktopError, match="group"):
        sender.send(wa.WhatsAppMessage(d.name, "hi", group=True))
    sender._select.assert_not_called()
    d.auto.SendKeys.assert_not_called()


@pytest.mark.parametrize("same", [False, True])
def test_webview_handoff_requires_same_document(chat_list, same):
    d = chat_list
    sender = wa.WhatsAppSender(d)
    sender.document = d.site
    sender._host_hwnd = d.hwnd = 517
    page = d.site if same else Node("Document")
    page.Value = d.site.Value
    window = Node("Window", "", page)
    window.NativeWindowHandle = 809
    window.ClassName = "Chrome_RenderWidgetHostHWND"
    d.auto.GetForegroundWindow = lambda: 809
    d.auto.GetForegroundControl = lambda: window

    def check():
        if d.hwnd != 809:
            raise DesktopError("focus changed")

    d.check = check
    if same:
        sender._check()
        assert d.hwnd == 809
    else:
        with pytest.raises(DesktopError, match="focus"):
            sender._check()


@pytest.fixture
def controller(monkeypatch):
    d = FakeDesktop(monkeypatch, False)
    d.auto.GetForegroundWindow = lambda: d.hwnd
    d.auto.WalkControl = walk_nodes
    d.auto.PatternId = SimpleNamespace(
        ScrollPattern="scroll", InvokePattern="invoke", TogglePattern="toggle"
    )
    d.hwnd = 517
    d.site.children = [d.main]
    c = WhatsAppController(d)
    c.document = d.site
    return c


def test_whatsapp_call_only_uses_verified_header(controller):
    d = controller.desktop
    voice = Node("Button", "Voice call")
    video = Node("Button", "Video call")
    d.main.children[0].children.extend([voice, video])
    controller._call(d.name, "video")
    video.Invoke.assert_called_once_with()
    voice.Invoke.assert_not_called()
    d.editor.Name = "Type a message to someone else"
    with pytest.raises(DesktopError):
        controller._call(d.name, "voice")
    voice.Invoke.assert_not_called()


def test_whatsapp_end_and_decline_call_work_on_popout_or_main_window(controller):
    d = controller.desktop
    end_btn = Node("Button", "End call")
    popout = Node("Window", "WhatsApp", end_btn)
    popout.NativeWindowHandle = 909
    popout.ProcessId = 42
    d.auto.GetRootControl = lambda: Node("Root", "", d.window, popout)
    d.auto.SetForegroundWindow = Mock()

    res = controller.perform(WhatsAppAction("end_call"))
    assert res == "WhatsApp · Call ended"
    end_btn.Invoke.assert_called_once_with()
    d.auto.SetForegroundWindow.assert_called_once_with(909)

    decline_btn = Node("Button", "Decline")
    popout.children = [decline_btn]
    res2 = controller.perform(WhatsAppAction("decline_call"))
    assert res2 == "WhatsApp · Call declined"
    decline_btn.Invoke.assert_called_once_with()


def message_row(sender="You:", text="example"):
    marker = Node("Group", sender)
    return Node(
        "DataItem",
        "",
        Node(
            "Group",
            "",
            marker,
            Node("Group", "", Node("Text", text)),
            Node("Group", "", Node("Button", "Delivered 12:00")),
        ),
        role="row",
    )


@pytest.mark.parametrize(
    "action,label",
    [("delete_everyone", "Delete for everyone"), ("delete_me", "Delete for me")],
)
def test_only_requested_delete_scope_on_latest_outgoing_text(controller, action, label):
    d = controller.desktop
    outgoing = message_row()
    d.main.children.extend(
        [message_row(text="older"), outgoing, message_row("Sam:", "reply")]
    )
    confirm = Node("Button", label)
    other = Node(
        "Button",
        "Delete for me" if action == "delete_everyone" else "Delete for everyone",
    )
    dialog = Node(
        "Group", "", Node("Text", "Delete message?"), confirm, other, role="dialog"
    )
    menu = Node("MenuItem", "Delete")
    menu.Invoke.side_effect = lambda: d.site.children.append(dialog)
    confirm.Invoke.side_effect = lambda: d.site.children.remove(dialog)
    controller._option = Mock(return_value=menu)
    controller._delete(d.name, action)
    assert controller._option.call_args.kwargs["inside"] is outgoing
    confirm.Invoke.assert_called_once_with()
    other.Invoke.assert_not_called()


def test_never_substitute_local_delete(controller):
    d = controller.desktop
    d.main.children.append(message_row())
    local = Node("Button", "Delete for me")
    dialog = Node("Group", "", Node("Text", "Delete message?"), local, role="dialog")
    menu = Node("MenuItem", "Delete")
    menu.Invoke.side_effect = lambda: d.site.children.append(dialog)
    controller._option = Mock(return_value=menu)
    with pytest.raises(DesktopError, match="unavailable"):
        controller._delete(d.name, "delete_everyone")
    local.Invoke.assert_not_called()


def test_chat_updated_before_delete(controller):
    d = controller.desktop
    d.main.children.append(message_row())
    item = Node("MenuItem", "Delete")

    def change(*args, **kwargs):
        d.main.children.append(message_row(text="newer"))
        return item

    controller._option = change
    with pytest.raises(DesktopError, match="changed"):
        controller._delete(d.name, "delete_everyone")
    item.Invoke.assert_not_called()


def test_refuse_old_text_when_scrolled_or_sender_is_unverified(controller):
    main = controller.desktop.main
    main.children.append(message_row("Someone else:", "You:"))
    with pytest.raises(DesktopError):
        controller._last_text(main)
    main.children.append(message_row())
    main.GetPattern = lambda _: SimpleNamespace(
        VerticallyScrollable=True, VerticalScrollPercent=74
    )
    with pytest.raises(DesktopError, match="Scroll"):
        controller._last_text(main)


def test_chat_menu_ignores_message_preview(controller):
    d = controller.desktop

    def item(name):
        return Node(
            "DataItem",
            "",
            Node(
                "DataItem",
                "",
                Node("DataItem", "", Node("Group", "", Node("Text", name))),
                Node("Text", d.name),
            ),
            role="row",
        )

    real = item(d.name)
    grid = Node(
        "DataGrid",
        "",
        Node("DataItem", "", Node("Text", "Chats", role="heading"), role="row"),
        item("Other"),
        real,
        Node("DataItem", "", Node("Text", "Messages", role="heading"), role="row"),
        item(d.name),
    )
    d.site.children.append(Node("Group", "", grid, aid="pane-side"))
    assert controller._chat_row(d.name) is real
    archive = Node("MenuItem", "Archive chat")
    controller._option = Mock(return_value=archive)
    controller._manage_row(real, d.name, "archive")
    controller._option.assert_called_once_with(real, "Archive chat")
    archive.Invoke.assert_called_once_with()


def test_ambiguous_status_does_not_view_first_one(controller):
    d = controller.desktop
    controller._tab = Mock()
    one = Node("Button", "", Node("DataItem", "Sam A"))
    two = Node("Button", "", Node("DataItem", "Sam B"))
    d.site.children.append(
        Node("List", "", Node("ListItem", "", one), Node("ListItem", "", two))
    )
    with pytest.raises(DesktopError):
        controller._status("Sam")
    one.Invoke.assert_not_called()
    controller._status("Sam B")
    two.Invoke.assert_called_once_with()


@pytest.mark.parametrize(
    "command,action,contact,web",
    [
        ("go to whatsapp and call Jo S", "voice", "Jo S", False),
        ("switch to WhatsApp web and video call Jo S", "video", "Jo S", True),
        ("call Jo S", "voice", "Jo S", False),
        ("video call Alex Smith", "video", "Alex Smith", False),
    ],
)
def test_go_to_whatsapp_and_bare_call_actions(command, action, contact, web):
    parsed = parse_whatsapp_action(command)
    assert parsed == WhatsAppAction(action, contact, web)


def test_go_to_whatsapp_send_and_safe_non_call_phrases():
    assert wa.parse_whatsapp("go to whatsapp and send hi to Sam") == wa.WhatsAppMessage(
        "Sam", "hi"
    )
    assert parse_whatsapp_action("How do I call Jo S?") is None
    assert parse_whatsapp_action("open notepad and type call Jo S") is None
    with pytest.raises(RejectedCommand):
        parse_whatsapp_action("call him")
    with pytest.raises(RejectedCommand):
        parse_whatsapp_action("call history")


def test_whatsapp_sender_reuses_open_window_without_relaunch(monkeypatch):
    site = Node("Document", "")
    site.Value = "https://web.whatsapp.com/"
    win = Node("Window", "WhatsApp - Google Chrome", site)
    win.NativeWindowHandle = 777
    win.ProcessId = 4242
    root = Node("Pane", "Desktop", win)
    proc = SimpleNamespace(pid=4242, exeName="chrome.exe")

    auto = SimpleNamespace(
        GetProcesses=lambda _: [proc],
        GetRootControl=lambda: root,
        GetForegroundControl=lambda: win,
    )
    desktop = SimpleNamespace(
        auto=auto,
        hwnd=0,
        check=lambda: None,
        wait=lambda fn, _msg, _sec=15: fn(),
    )
    sender = wa.WhatsAppSender(desktop)
    sender._check = Mock()
    sender._focus_window = Mock()

    plan = SimpleNamespace(
        kind="browser_url",
        executable=r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    )
    monkeypatch.setattr(
        wa.DesktopAppResolver, "resolve_launch_plan", Mock(return_value=plan)
    )
    launch = Mock()
    monkeypatch.setattr(wa, "execute_launch_resolution", launch)

    sender._open(web=False)
    launch.assert_not_called()
    sender._focus_window.assert_called_once_with(win)
    sender._check.assert_called_once_with()


@pytest.mark.parametrize(
    "command",
    [
        "cut the call with mithun",
        "cut the video call",
        "cut the voice call with mithun",
        "cut call on whatsapp with mithun",
        "close the call",
    ],
)
def test_end_call_with_contact_and_media_phrases(command):
    parsed = parse_whatsapp_action(command)
    assert parsed == WhatsAppAction("end_call")


def test_end_call_never_clicks_window_close_button(controller):
    d = controller.desktop
    close_btn = Node("Button", "Close")
    end_btn = Node("Button", "End call", aid="EndCallButton")
    popout = Node("Window", "WhatsApp", close_btn, end_btn)
    popout.NativeWindowHandle = 992
    popout.ProcessId = 42
    d.auto.GetRootControl = lambda: Node("Pane", "Desktop", d.window, popout)

    res = controller._end_call()
    assert res == "WhatsApp · Call ended"
    close_btn.Invoke.assert_not_called()
    end_btn.Invoke.assert_called_once_with()


def test_whatsapp_shortforms_and_genz_slang():
    assert wa.parse_whatsapp("dm Sam hi on wa") == wa.WhatsAppMessage("Sam", "hi")
    assert wa.parse_whatsapp("msg Priya running late on wp") == wa.WhatsAppMessage(
        "Priya", "running late"
    )
    assert parse_whatsapp_action("open wa and call Mithun") == WhatsAppAction(
        "voice", "Mithun", False
    )
    assert parse_whatsapp_action("vc Mithun on wa") == WhatsAppAction(
        "video", "Mithun", False
    )
    assert parse_whatsapp_action("cut the call with mithun rn") == WhatsAppAction(
        "end_call"
    )
    assert wa.parse_whatsapp("send hi to mithun") == wa.WhatsAppMessage("mithun", "hi")
    assert wa.parse_whatsapp("dm mithun hi") == wa.WhatsAppMessage("mithun", "hi")


def test_walk_skips_foreign_document_trees_and_ignores_non_picker_node_count():
    foreign_doc = Node("Document", "Dashboard", *[Node("Button", f"b{i}") for i in range(600)])
    foreign_doc.Value = "http://127.0.0.1:8765/workflows"
    wa_doc = Node("Document", "WhatsApp")
    wa_doc.Value = "https://web.whatsapp.com/"
    chrome_win = Node(
        "Window",
        "Google Chrome",
        *[Node("Button", f"tb{i}") for i in range(500)],
        foreign_doc,
        wa_doc,
    )
    walked = list(wa._walk(chrome_win, depth=18))
    assert wa_doc in walked
    assert foreign_doc in walked
    assert not any(c in walked for c in foreign_doc.children)
    with pytest.raises(DesktopError, match="specific contact"):
        list(wa._walk(chrome_win, depth=18, limit=50, error_on_limit=True))
