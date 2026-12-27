"""Run the trained classifier and safety checks without dispatching real input."""

import hashlib
import json
from unittest.mock import Mock

import pytest

from scripts import setup_laptop
from taskdive.agents import intent_model
from taskdive.agents.desktop_plan import DesktopError, _prepare, compile_command
from taskdive.enclave import PIIEnclave


@pytest.mark.parametrize(
    ("request_text", "expected"),
    [
        ("Could you pull up Notepad for me please?", "open notepad"),
        ("hey can u opn notpad real quick", "open notepad"),
        ("I need the calculator app please", "open calculator"),
        ("take me back to the text editor", "switch to notepad"),
        ("make Notepad bigger please", "switch to notepad and maximize"),
        (
            "put Notepad on the left side of my screen",
            "switch to notepad and snap left",
        ),
        ("move the page upwards a bit", "scroll up"),
        ("Can I go back a tab?", "previous tab"),
        ("highlight everything and then copy it", "select all and copy"),
        ("what's eight plus twelve?", "calculate 8+12"),
        ("how much is twenty-five times four", "calculate 25*4"),
        ("add 18 and 23", "calculate 18+23"),
        ("subtract 5 from 82", "calculate 82-5"),
        ("please divide 19 by 4", "calculate 19/4"),
        ("redo my last change", "redo"),
        ("please click the Edit menu", "click edit"),
        ("opn notpad and after that maxmize", "open notepad and maximize"),
        ("could u plz opn calculatr buddy", "open calculator"),
    ],
)
def test_conversational_intent(request_text, expected):
    assert _prepare(request_text, PIIEnclave()) == (expected, None)


def test_conversational_catalog_launch_keeps_the_named_app():
    assert _prepare("Could you pull up WhatsApp for me?", PIIEnclave()) == (
        "open whatsapp",
        None,
    )
    with pytest.raises(DesktopError):
        _prepare("Open Spotify then minimize it", PIIEnclave())


def test_protected_text_is_never_interpreted_or_exposed_to_qwen():
    client = Mock()
    client.infer_vision_json.return_value.parsed = {
        "steps": [
            {"action": "open", "value": "notepad"},
            {"action": "type", "value": "[TEXT_1]"},
        ]
    }
    enclave = PIIEnclave()
    text = "Don't open Paint and send foo@example.com!"
    plan = compile_command(f'pull up Notepad and jot down "{text}"', client, enclave)
    assert (
        client.infer_vision_json.call_args.args[1] == "open notepad and type [TEXT_1]"
    )
    assert enclave.vault.detokenize(plan.steps[-1].value) == text


@pytest.mark.parametrize(
    "text",
    [
        "don't start up Notepad",
        "What does the undo button do?",
        "is Calculator open?",
        "I opened Paint yesterday",
        "How can I launch Excel?",
        "please open Chrome or Edge",
        "open notepad and email the result",
        "could you delete a file",
        "take me there",
        "What would happen if I opened Notepad?",
        "can you write and send an email?",
        "hide my browser",
        "maximize Spotify",
        "open anything",
        "launch Notepad then reboot",
        "open notepad and do some stuff",
        "can you run powershell",
    ],
)
def test_unknown_or_unsafe_requests_never_reach_planner(text):
    client = Mock()
    with pytest.raises(DesktopError):
        compile_command(text, client, PIIEnclave())
    client.infer_vision_json.assert_not_called()


def test_train_and_reload(tmp_path, monkeypatch):
    monkeypatch.setattr(intent_model, "WEIGHTS", tmp_path / "intent.npz")
    data = intent_model.CORPUS.read_bytes()
    model = intent_model.IntentModel.train(data)
    assert set(model.labels) == set(json.loads(data))
    model.save(intent_model.WEIGHTS)
    intent_model.load_intents.cache_clear()
    try:
        loaded = intent_model.load_intents()
        assert loaded.predict("get appname started") == model.predict(
            "get appname started"
        )
        assert loaded.predict("take me back to appname")[0] == "switch"
    finally:
        intent_model.load_intents.cache_clear()


def test_complete_cached_weights_work_offline_and_corruption_is_detected(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(setup_laptop, "MODELS_DIR", tmp_path)
    model = tmp_path / setup_laptop.NLP_FILENAME
    model.write_bytes(b"local weights")
    monkeypatch.setattr(
        setup_laptop, "NLP_SHA256", hashlib.sha256(model.read_bytes()).hexdigest()
    )
    assert setup_laptop.download_nlp_model() == model
    model.write_bytes(b"partial")
    with pytest.raises(RuntimeError, match="SHA-256"):
        setup_laptop.download_nlp_model()
