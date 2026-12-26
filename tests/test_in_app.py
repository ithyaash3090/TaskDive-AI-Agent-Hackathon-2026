"""Exercise the Windows command path without real keyboard, mouse or network events."""

from types import SimpleNamespace
from unittest.mock import Mock, call
from urllib.parse import parse_qs, urlsplit

import cv2
import numpy as np
import pytest

from taskdive.agents import app_controls, paint
from taskdive.agents.app_launcher import DesktopAppResolver
from taskdive.agents.desktop_language import DesktopError
from taskdive.agents.in_app import ControlSequence, InAppTask, desktop_steps
from taskdive.agents.media_controls import MediaRequest
from taskdive.agents.whatsapp import WhatsAppMessage
from taskdive.enclave import PIIEnclave
from taskdive.guard.desktop import DesktopCommandGate
from taskdive.schemas import (
    BoundingBox,
    GroundSource,
    PlannedStep,
    RiskTier,
    UIElementNode,
)


def steps(text):
    return desktop_steps(text, PIIEnclave(), foreground=42)


@pytest.mark.parametrize(
    "text,shape",
    [
        ("paint app draw a circle", "circle"),
        ("Open Paint and draw a circle", "circle"),
        ("Please draw a square in Microsoft Paint", "square"),
        ("launch mspaint, then make an oval", "oval"),
        ("open MS Paint and then draw a triangle", "triangle"),
        ("Paint, sketch a line", "line"),
        ("in paint draw a rectangle", "rectangle"),
        ("paint app draw an ellipse", "ellipse"),
    ],
)
def test_drawing_never_compiles_as_launch_alone(text, shape):
    assert steps(text) == [paint.Drawing(shape)]


@pytest.mark.parametrize(
    "command",
    [
        "Don't open paint and draw a circle",
        "Open Paint and draw a circle and delete it",
        "Open Paint and draw a blue circle",
        "Open Paint and draw a circle or a square",
        "Open Notes and click New then delete everything",
        "Open Calculator and perform 1+",
        "How do I open Paint and draw a circle?",
    ],
)
def test_partial_or_ambiguous_requests_do_not_dispatch(command):
    with pytest.raises(DesktopError):
        steps(command)


def test_specialist_and_native_routes_keep_payloads():
    assert steps("open whatsapp and send Hello to Alex M") == [
        WhatsAppMessage("Alex M", "Hello")
    ]
    assert steps("Open Spotify and play Yellow by Coldplay") == [
        MediaRequest("Spotify", "track", "Yellow", "Coldplay")
    ]
    assert [
        s.action for s in steps('open notepad and type "click Send then click Delete"')
    ] == ["open", "type"]
    assert steps("open calculator and perform 1+1")[-1].value == "1+1"
    assert steps("open Google Chrome")[0].value == "chrome"
    assert steps("open Google Drive")[0].value == "google drive"
    assert steps("In this app, go to Home")[0].hwnd == 42
    assert steps("open Example App and click Play")[0].app == "Example App"


def test_two_step_plan_and_literal_value():
    plan = steps(
        'open Notes and click New then fill Title with "Click here then click Delete"'
    )
    assert isinstance(plan[0], ControlSequence)
    first, second = plan[0].controls
    assert first.label == "New"
    assert second.value == "Click here then click Delete"
    assert second.app == first.app == "Notes"


@pytest.mark.parametrize(
    "verb",
    [
        "launch",
        "open",
        "open_app",
        "noop",
        "read",
        "inspect",
        "hover",
        "hotkey",
        "type",
    ],
)
def test_vision_cannot_relaunch_or_claim_noop_as_completion(verb):
    req = steps("open YouTube and change the theme")[0]
    assert req == InAppTask("YouTube", "change the theme")
    gate = DesktopCommandGate(req.task, in_app=True)
    target = UIElementNode(
        element_id="theme",
        name="Theme",
        source=GroundSource.UIA_FAST_PATH,
        bounds=BoundingBox(x=5, y=10, width=20, height=25),
    )
    step = PlannedStep(
        intent="Change theme",
        action_type=verb,
        risk_tier=RiskTier.REVERSIBLE_UI,
        target=target,
    )
    assert not gate.evaluate(step).allowed
    assert gate.evaluate(step.model_copy(update={"action_type": "click"})).allowed


@pytest.mark.parametrize(
    "app,host,param",
    [
        ("YouTube website", "www.youtube.com", "search_query"),
        ("https://www.youtube.com/", "www.youtube.com", "search_query"),
        ("github.com", "github.com", "q"),
        ("google", "www.google.com", "q"),
        ("Bing", "www.bing.com", "q"),
        ("DuckDuckGo", "duckduckgo.com", "q"),
    ],
)
def test_search_has_exact_origin_and_query(monkeypatch, app, host, param):
    request = steps(f"open {app} and search for C++ & dogs")[0]
    resolver = DesktopAppResolver(which_fn=lambda exe: "chrome.exe")
    plan = resolver.resolve_launch_plan(request.app)
    assert plan.kind == "browser_url"
    bound = Mock()
    monkeypatch.setattr(app_controls, "_bind_web", bound)
    app_controls._search_page(Mock(), plan, request.value)
    url = bound.call_args.args[1].args[0]
    assert urlsplit(url).hostname == host
    assert parse_qs(urlsplit(url).query) == {param: ["C++ & dogs"]}
    matches = bound.call_args.kwargs["matches"]
    assert matches(url)
    assert not matches(plan.url)
    assert not matches(url.replace(host, "example.org"))
    assert not matches(url.replace("dogs", "cats"))


def test_circle_verified_only_at_requested_location():
    image = np.full((480, 720, 3), 255, np.uint8)
    box = paint._placement(image, "circle")
    x, y, w, h = box
    assert w == h
    assert not paint._verified(image, "circle", box)
    wrong = image.copy()
    cv2.rectangle(wrong, (x, y), (x + w, y + h), (0, 0, 0), 3)
    assert not paint._verified(wrong, "circle", box)
    assert not paint._verified(np.zeros_like(image), "circle", box)
    cv2.circle(image, (x + w // 2, y + h // 2), w // 2, (0, 0, 0), 3)
    assert paint._verified(image, "circle", box)
    with pytest.raises(DesktopError):
        paint._placement(np.zeros_like(image), "circle")


def test_drag_always_releases_on_focus_loss(monkeypatch):
    user = Mock()
    user.GetAsyncKeyState.return_value = 0
    monkeypatch.setattr(
        paint.ctypes, "windll", SimpleNamespace(user32=user), raising=False
    )
    check = Mock(side_effect=[None, None, None, DesktopError("Focus lost")])
    with pytest.raises(DesktopError):
        paint._drag((10, 10), (20, 20), check)
    assert user.mouse_event.call_args_list == [call(2, 0, 0, 0, 0), call(4, 0, 0, 0, 0)]
