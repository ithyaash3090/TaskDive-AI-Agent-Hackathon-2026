"""Exercise the desktop planner and Notepad character dispatch without a live editor."""

import threading
from unittest.mock import Mock

import pytest

from taskdive.agents import windows_desktop
from taskdive.agents.desktop_language import RejectedCommand
from taskdive.agents.desktop_plan import Action
from taskdive.agents.in_app import NewNote, NotepadWriteRequest, SaveNote, desktop_steps
from taskdive.agents.sample_text import sample_intro
from taskdive.enclave import PIIEnclave


def test_all_sample_lengths_use_whole_words_and_finish_sentences():
    for count in range(1, 201):
        text = sample_intro(count)
        assert len(text.split(" ")) == count
        assert text.endswith((".", "!"))
        assert all(word.rstrip(".,!").isalpha() for word in text.split(" "))
        if count >= 50:
            assert len(set(text.lower().split())) > count // 3


@pytest.mark.parametrize(
    "command,count",
    [
        ("hey open np and write a 100-word intro pls", 100),
        ("open a blank notepad and write a short introduction", 100),
        ("type 100 words in a new notepad", 100),
        ("open notepad and type twenty-five words", 25),
        ("open notepad and type 100 random words in complete sentences", 100),
        ("I would like you to open notepad and write a hundred words", 100),
        ("would you mind opening notepad and typing 100 words?", 100),
        ("open notepad and type one hundred and twenty words", 120),
        ("write an introduction of 50 words in a fresh notepad", 50),
    ],
)
def test_conversational_word_counts(command, count):
    enclave = PIIEnclave()
    launch, insert = desktop_steps(command, enclave)
    assert launch == Action(action="open", value="notepad")
    assert insert.action == "type"
    assert insert.value.startswith("[TEXT_")
    assert len(enclave.vault.detokenize(insert.value).split()) == count


def test_word_count_is_not_a_literal_or_an_excuse_to_ignore_a_topic():
    enclave = PIIEnclave()
    _, insert = desktop_steps('open notepad and type "100 words"', enclave)
    assert enclave.vault.detokenize(insert.value) == "100 words"
    _, writing = desktop_steps("open notepad and type 100 words about astronomy", enclave)
    assert writing == NotepadWriteRequest("100 words about astronomy")
    for count in (0, 201):
        with pytest.raises(RejectedCommand, match="200"):
            desktop_steps(f"open notepad and type {count} words", enclave)
    with pytest.raises(RejectedCommand):
        desktop_steps("do not open notepad and type 100 words", enclave)


def test_exact_sample_can_be_saved_without_model_generation():
    enclave = PIIEnclave()
    new, insert, save = desktop_steps("open notepad and type 100 words and save it", enclave)
    assert new == NewNote() and save == SaveNote()
    assert insert.action == "type"
    assert len(enclave.vault.detokenize(insert.value).split()) == 100


def test_100_words_reach_a_fresh_notepad_document(monkeypatch):
    enclave = PIIEnclave()
    launch, insert = desktop_steps("open notepad and type 100 words", enclave)
    assert launch == Action(action="open", value="notepad")
    desktop = windows_desktop.WindowsDesktop(Mock(), threading.Event(), enclave)
    desktop.hwnd = 10
    desktop.auto.GetForegroundWindow.return_value = 10
    desktop.app = "notepad"
    desktop.fresh_document = True
    old = Mock()
    old.GetTextPattern.return_value.DocumentRange.GetText.return_value = "hi"
    new = Mock(HasKeyboardFocus=True, NativeWindowHandle=11)
    pattern = new.GetTextPattern.return_value
    pattern.GetSelection.return_value = []
    received = []
    pattern.DocumentRange.GetText.side_effect = lambda limit: "".join(received)[:limit]
    desktop.notepad_editor = Mock(side_effect=[old, new])
    desktop.window_target = Mock(return_value="notepad")
    desktop.dispatch = Mock()

    def send(hwnd, message, unit, *_):
        assert (hwnd, message) == (11, 0x0102)
        received.append(chr(unit))
        return 1

    win = Mock()
    win.user32.SendMessageTimeoutW = send
    monkeypatch.setattr(windows_desktop.ctypes, "windll", win, raising=False)
    desktop.perform(insert)
    desktop.dispatch.assert_called_once_with("hotkey", "notepad", "ctrl+n")
    text = "".join(received)
    assert text == enclave.vault.detokenize(insert.value)
    assert len(text.split()) == 100
    assert text.startswith("Hello, my name is ")
