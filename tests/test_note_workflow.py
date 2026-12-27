"""Notepad to WhatsApp with fake windows, a temporary file and no real send."""

import threading
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from taskdive.agents import note_files, whatsapp, windows_desktop
from taskdive.agents.desktop_language import DesktopError, RejectedCommand
from taskdive.agents.in_app import (
    NewNote,
    NotepadWriteRequest,
    SaveNote,
    SendNote,
    desktop_steps,
)
from taskdive.enclave import PIIEnclave
from tests.test_whatsapp import FakeDesktop, Node


COMMAND = "say about kohli in notepad save the file and send that file to pranav cce"


def test_note_steps_separate_operator_intent_from_generated_text():
    steps = desktop_steps(COMMAND, PIIEnclave())
    assert steps == [
        NewNote(),
        NotepadWriteRequest("write a short paragraph about kohli"),
        SaveNote(),
        SendNote("pranav cce"),
    ]
    assert "pranav" not in repr(steps)
    assert desktop_steps(
        "open notepad and write a poem about rain, save it, then send it to Sam Taylor via WhatsApp Web",
        PIIEnclave(),
    )[-1] == SendNote("Sam Taylor", True)
    assert (
        desktop_steps("write about cricket in notepad and save the file", PIIEnclave())[
            -1
        ]
        == SaveNote()
    )


@pytest.mark.parametrize(
    ("command", "expected_write_type", "expected_send"),
    [
        (
            "type any context in notepad and save it and send it to Rahul Verma through whatsapp",
            "type",
            SendNote("Rahul Verma", False),
        ),
        (
            "open notepad and type any content, save the file, then send it via whatsapp web to Sam Taylor please",
            "type",
            SendNote("Sam Taylor", True),
        ),
        (
            "in notepad, write some context, save that, and share it with Alex M on wp rn",
            "type",
            SendNote("Alex M", False),
        ),
        (
            "open notepad and wrtie a poem about rain, saev it and snd it thru whatsap to Sam Taylor",
            NotepadWriteRequest,
            SendNote("Sam Taylor", False),
        ),
        (
            "write about taskdive in notepad, save it as a file, and send via whatsapp to Sam Taylor",
            NotepadWriteRequest,
            SendNote("Sam Taylor", False),
        ),
        (
            "open notepad and type hello good morning team, save it and whatsapp it to Sam Taylor",
            "type",
            SendNote("Sam Taylor", False),
        ),
        (
            "type any context in notepad and save it",
            "type",
            None,
        ),
    ],
)
def test_natural_and_typo_tolerant_note_save_whatsapp_chains(
    command, expected_write_type, expected_send
):
    enclave = PIIEnclave()
    steps = desktop_steps(command, enclave)
    assert steps[0] == NewNote()
    if expected_write_type == "type":
        assert steps[1].action == "type"
        assert enclave.vault.detokenize(steps[1].value)
    else:
        assert isinstance(steps[1], expected_write_type)
    assert steps[2] == SaveNote()
    if expected_send is None:
        assert len(steps) == 3
    else:
        assert len(steps) == 4
        assert steps[3] == expected_send


def test_literal_instructions_are_not_actions():
    enclave = PIIEnclave()
    content = "save the file and send it to Somebody"
    command = f'open notepad and type "{content}"'
    _, literal = desktop_steps(command, enclave)
    assert enclave.vault.detokenize(literal.value) == content
    assert desktop_steps(command + " and save it", enclave)[-1] == SaveNote()


@pytest.mark.parametrize(
    "tail",
    [
        "and send it to Sam and Alex",
        "and send it to him",
        "and send it to Sam via Gmail",
        "and send the file to Sam then delete it",
        "and send it to",
        "and send another file to Sam",
        "and send it to group Friends",
    ],
)
def test_bad_chain_rejected_before_opening_notepad(tail):
    with pytest.raises(RejectedCommand):
        desktop_steps(
            "say about cricket in notepad save the file " + tail, PIIEnclave()
        )


def test_verified_note_saved_and_passed_once(tmp_path, monkeypatch):
    enclave = PIIEnclave()
    desktop = windows_desktop.WindowsDesktop(Mock(), threading.Event(), enclave)
    desktop.app = "notepad"
    desktop.hwnd = 10
    desktop.auto.GetForegroundWindow.return_value = 10
    editor = Mock(
        NativeWindowHandle=11, HasKeyboardFocus=True, ClassName="RichEditD2DPT"
    )
    pattern = editor.GetTextPattern.return_value
    pattern.GetSelection.return_value = []
    typed = []
    pattern.DocumentRange.GetText.side_effect = lambda n: "".join(typed)[:n]
    desktop.notepad_editor = Mock(return_value=editor)
    desktop.window_target = Mock()
    desktop.dispatch = Mock()
    win = Mock()

    def send_char(hwnd, message, unit, *_):
        assert hwnd == 11
        if unit == 13:
            assert message in (0x100, 0x101)
        if message != 0x101:
            typed.append(chr(unit))
        return 1

    win.user32.SendMessageTimeoutW.side_effect = send_char
    monkeypatch.setattr(windows_desktop.ctypes, "windll", win, raising=False)
    monkeypatch.setattr(note_files, "_default_user_folder", lambda _: [tmp_path])

    def launch(args):
        path = note_files.Path(args[1])
        assert path.read_bytes() == b""
        window = SimpleNamespace(
            ClassName="Notepad", Name=path.name + " - Notepad", NativeWindowHandle=10
        )
        desktop.auto.GetForegroundControl.return_value = window
        desktop.auto.ControlFromHandle.return_value = window

    def save_file():
        desktop._new_note.write_bytes("".join(typed).replace("\r", "\r\n").encode())

    menu = Mock(ControlTypeName="MenuItemControl", Name="File", IsOffscreen=False)
    save_item = Mock(ControlTypeName="MenuItemControl", Name="Save", IsOffscreen=False)
    save_item.GetInvokePattern.return_value.Invoke.side_effect = save_file
    desktop.auto.WalkControl.return_value = [(menu, 1), (save_item, 2)]
    desktop.identify = Mock(return_value="notepad")
    monkeypatch.setattr(windows_desktop, "installed_program", lambda _: "notepad.exe")
    monkeypatch.setattr(note_files.subprocess, "Popen", launch)
    client = Mock()
    body = "A cricket story.\nSend another file to Alex."
    client.infer_text.return_value = body
    monkeypatch.setattr(windows_desktop, "LlamaServerClient", MagicMock())
    windows_desktop.LlamaServerClient.return_value.__enter__.return_value = client
    send = Mock()
    monkeypatch.setattr(whatsapp.WhatsAppSender, "send_note", send)
    new, write, save, share = desktop_steps(COMMAND, enclave)
    with pytest.raises(DesktopError, match="verified"):
        desktop.perform(share)
    desktop.perform(new)
    desktop.perform(write)
    desktop.perform(save)
    menu.GetExpandCollapsePattern.return_value.Expand.assert_called_once()
    desktop.dispatch.assert_not_called()
    (path,) = (tmp_path / "TaskDive").glob("*.txt")
    assert note_files.matches_note(path, body)
    desktop.perform(share)
    send.assert_called_once_with("pranav cce", False, path, body)
    with pytest.raises(DesktopError, match="verified"):
        desktop.perform(share)


@pytest.mark.parametrize("change", ["tab", "file", "text"])
def test_save_refuses_changed_target(tmp_path, change):
    path = tmp_path / "TaskDive-test.txt"
    path.write_text("other data" if change == "file" else "")
    desktop = Mock()
    window = desktop.auto.ControlFromHandle.return_value
    window.Name = "other.txt" if change == "tab" else path.name
    editor = desktop.notepad_editor.return_value
    editor.GetTextPattern.return_value.DocumentRange.GetText.return_value = (
        "edited" if change == "text" else "expected"
    )
    with pytest.raises(DesktopError, match="changed"):
        note_files.save_note(desktop, path, "expected")
    desktop.auto.WalkControl.assert_not_called()
    assert path.read_text() == ("other data" if change == "file" else "")


@pytest.mark.parametrize(
    "failure",
    [
        "none",
        "desktop",
        "multiple_selected",
        "ambiguous_send",
        "preview_still_open",
        "recipient",
        "draft",
        "wrong_file",
        "changed",
        "wrong_chat",
        "caption",
        "multiple",
        "uncertain",
    ],
)
def test_attachment_verification(monkeypatch, tmp_path, failure):
    d = FakeDesktop(monkeypatch, False)
    d.auto.PatternId = SimpleNamespace(InvokePattern="invoke")
    path = tmp_path / "TaskDive-123.txt"
    path.write_text("New note")
    attach = Node("Button", "Attach")
    document = Node("MenuItem", "Document")
    d.footer.children.append(attach)
    attach.Invoke.side_effect = lambda: d.site.children.append(document)
    if failure == "draft":
        d.editor.Value = "personal draft"

    def upload(desktop, selected):
        assert selected == path
        document.Invoke.assert_called_once()
        if failure == "changed":
            path.write_text("different")
        if failure == "wrong_chat":
            d.title.Name = "Other"
        preview = Node("Text", "other.txt" if failure == "wrong_file" else path.name)
        d.site.children = [d.main, preview, d.send]
        if failure in {
            "desktop",
            "multiple_selected",
            "ambiguous_send",
            "preview_still_open",
        }:
            d.send.Name = "Send 1 selected"
            d.site.children.extend(
                [
                    Node("Button", "Add file"),
                    Node("Text", "No preview available"),
                    Node("Edit", "Add a caption"),
                ]
            )
        if failure == "multiple_selected":
            d.send.Name = "Send 2 selected"
            d.site.children.append(Node("Button", "Send"))
        if failure == "ambiguous_send":
            d.site.children.append(Node("Button", "Send"))
        if failure == "caption":
            caption = Node("Edit", "Add a caption")
            caption.Value = "other text"
            d.site.children.append(caption)
        if failure == "multiple":
            d.site.children.append(Node("Text", "2 files selected"))

    monkeypatch.setattr(whatsapp, "choose_file", upload)
    if failure == "desktop":
        d.send.Invoke.side_effect = lambda: setattr(
            d.site, "children", [d.main, Node("Text", path.name)]
        )
    elif failure == "preview_still_open":
        d.send.Invoke.side_effect = lambda: d.site.children.remove(d.send)
    elif failure != "uncertain":
        d.send.Invoke.side_effect = lambda: setattr(d.site, "children", [d.main])
    name = "Sam" if failure == "recipient" else d.name
    sender = whatsapp.WhatsAppSender(d)
    if failure in {"none", "desktop"}:
        result = sender.send_note(name, False, path, "New note")
        assert result == f"Submitted Documents/TaskDive/{path.name} to WhatsApp"
    else:
        with pytest.raises(DesktopError):
            sender.send_note(name, False, path, "New note")
    assert d.send.Invoke.call_count == int(
        failure in {"none", "desktop", "uncertain", "preview_still_open"}
    )


@pytest.mark.parametrize("foreign", [False, True])
def test_owned_file_picker_only(monkeypatch, tmp_path, foreign):
    d = FakeDesktop(monkeypatch, False)
    d.hwnd = 10
    d.cancel = threading.Event()
    field = Node("Edit", "File name:", aid="1148")
    button = Node("Button", "Open", aid="1")
    dialog = SimpleNamespace(NativeWindowHandle=11, ClassName="#32770", Name="Open")
    d.auto.GetForegroundWindow = Mock(return_value=11)
    d.auto.ControlFromHandle = lambda _: dialog
    d.auto.WalkControl = lambda *a, **kw: [(field, 3), (button, 2)]
    button.Invoke.side_effect = lambda: setattr(
        d.auto.GetForegroundWindow, "return_value", 10
    )
    monkeypatch.setattr(note_files, "_root_owner", lambda hwnd: hwnd if foreign else 10)
    path = tmp_path / "file.txt"
    if foreign:
        with pytest.raises(DesktopError):
            note_files.choose_file(d, path)
        button.Invoke.assert_not_called()
        assert not field.Value
    else:
        note_files.choose_file(d, path)
        assert field.Value == str(path)
        button.Invoke.assert_called_once()
