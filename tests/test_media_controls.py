"""Player matching and desktop skill memory, without launching apps."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from taskdive.agents import media_controls
from taskdive.agents.app_controls import ControlRequest
from taskdive.agents.control_memory import ControlMemory
from taskdive.agents.desktop_language import DesktopError
from taskdive.agents.in_app import desktop_steps
from taskdive.enclave import PIIEnclave
from taskdive.agents.media_controls import (
    MediaPlayer,
    MediaRequest,
    _track_button,
    parse_media,
)


@pytest.mark.parametrize(
    "text,title,artist",
    [
        (
            "Open Spotify and play Moonlight Sonata by Ludwig van Beethoven",
            "Moonlight Sonata",
            "Ludwig van Beethoven",
        ),
        ('Play "Stand by Me" by Ben E. King on Spotify', "Stand by Me", "Ben E. King"),
        ("In Spotify, play the song Yellow", "Yellow", ""),
        ("Open Spotify then play Sunrise", "Sunrise", ""),
    ],
)
def test_track_commands(text, title, artist):
    assert parse_media(text) == MediaRequest("Spotify", "track", title, artist)


@pytest.mark.parametrize(
    "text,action",
    [
        ("Pause music on Music", "pause"),
        ("next song in Music", "next"),
        ("open Music and skip to the next track", "next"),
        ("Turn on shuffle in Music", "shuffle"),
        ("unmute music on Music", "unmute"),
    ],
)
def test_player_commands(text, action):
    assert parse_media(text).action == action


def node(kind, name, *children):
    return SimpleNamespace(
        Name=name,
        ControlTypeName=kind + "Control",
        IsEnabled=True,
        IsOffscreen=False,
        LocalizedControlType="row",
        GetChildren=lambda: children,
    )


def test_player_uses_exact_result_instead_of_first_play_button(tmp_path):
    other = node("Button", "Play Sunrise by Other")
    actual = node("Button", "Play Sunrise by Example")
    root = node(
        "Document",
        "",
        node("Button", "Play"),
        node("DataItem", "Sunrise", other),
        node("DataItem", "Sunrise", actual),
    )
    req = MediaRequest("Spotify", "track", "Sunrise", "Example")
    assert _track_button(root, req) is actual
    assert (
        _track_button(root, MediaRequest("Spotify", "track", "Sun", "Example")) is None
    )

    def invoke():
        actual.Name = "Pause Sunrise by Example"

    player = MediaPlayer(Mock())
    player._open = Mock()
    player.check = Mock()
    player.memory = ControlMemory("example", tmp_path)
    player.root = root
    player.origin = "open.spotify.com"
    player.desktop.wait = lambda condition, *args: condition()
    pattern = Mock()
    pattern.Invoke.side_effect = invoke
    actual.GetPattern = lambda _: pattern
    assert "Pause" in player.perform(req)
    pattern.Invoke.assert_called_once_with()
    player.root = node("Document", "", node("Button", "Log in"), actual)
    with pytest.raises(DesktopError, match="Sign in"):
        player.perform(req)
    pattern.Invoke.assert_called_once_with()


def test_memory_is_per_installation_and_never_adds_unavailable_methods(tmp_path):
    m = ControlMemory("player.exe", tmp_path)
    m.remember("next", "next song")
    choices = ["next", "next song"]
    assert (
        ControlMemory("player.exe", tmp_path).preferred("next", choices)[0]
        == "next song"
    )
    assert ControlMemory("other.exe", tmp_path).preferred("next", choices)[0] == "next"
    assert m.preferred("next", ["next"]) == ["next"]
    m.path.write_text("broken")
    assert m.preferred("next", choices) == choices


@pytest.mark.parametrize(
    "command,app,title,artist",
    [
        (
            "open youtube and search aeroplane song and play",
            "youtube",
            "aeroplane song",
            "",
        ),
        (
            "Open YouTube and search for Yellow by Coldplay and play it",
            "YouTube",
            "Yellow",
            "Coldplay",
        ),
        ("Find Sunrise and play it on Music", "Music", "Sunrise", ""),
        (
            "Open Spotify and search and play Sunrise by Example",
            "Spotify",
            "Sunrise",
            "Example",
        ),
        ("Watch Sunrise on YouTube", "YouTube", "Sunrise", ""),
    ],
)
def test_music_follows_search(command, app, title, artist):
    assert desktop_steps(command, PIIEnclave()) == [
        MediaRequest(app, "track", title, artist)
    ]


def test_no_unrequested_playback():
    assert desktop_steps("Open YouTube and search for jazz", PIIEnclave()) == [
        ControlRequest("YouTube", "search", "Search", "jazz")
    ]


def video_link(label, url):
    link = node("Hyperlink", label)
    link.GetValuePattern = lambda: SimpleNamespace(Value=url)
    link.AutomationId = "video-title"
    return link


def test_find_real_title_link_inside_heading():
    req = MediaRequest("YouTube", "track", "aeroplane song")
    url = "https://www.youtube.com/watch?v=abcdefghijk&list=example"
    result = video_link(
        "Artist - Aeroplane (Music Video) | Credits 3 minutes, 51 seconds", url
    )
    root = node(
        "Document",
        "",
        video_link(
            "Artist - Aeroplane (Official Video)",
            url.replace("youtube.com", "example.org"),
        ),
        video_link("Artist - Aeroplane (Karaoke)", url),
        video_link("Mix - Artist - Aeroplane", url),
        video_link("Artist - Aeroplane", "https://www.youtube.com/shorts/abcdefghijk"),
        node("Text", "Heading", result),
    )
    assert media_controls._video_link(root, req, Mock()) == (result, "abcdefghijk")
    assert (
        media_controls._video_link(
            root, MediaRequest("YouTube", "track", "Aeroplane", "Unrelated"), Mock()
        )
        is None
    )


def test_ads_never_supply_elapsed_content_time():
    button = node("Button", "Pause keyboard shortcut k")
    button.ClassName = "ytp-play-button ytp-button"
    slider = node("Slider", "Seek slider")
    slider.ClassName = "ytp-progress-bar"
    slider.GetRangeValuePattern = lambda: SimpleNamespace(Value=4, Maximum=30)
    player = node("Group", "", button, slider)
    player.ClassName = "html5-video-player ad-showing"
    assert media_controls._player_status(player) == (button, "pause", None)
    player.ClassName = "html5-video-player playing-mode"
    assert media_controls._player_status(player) == (button, "pause", 4)


@pytest.mark.parametrize(
    "elapsed,success",
    [
        ([None, None, None, None], False),
        ([0, 0, 0, 0], False),
        ([None, None, 0, 1], True),
        ([0, "replaced", 0, 1], True),
    ],
)
def test_video_requires_advancing_time_and_dispatches_once(
    monkeypatch, elapsed, success
):
    url = "https://www.youtube.com/watch?v=abcdefghijk"
    link = video_link("Artist - Aeroplane (Music Video)", url)
    player = node("Group", "")
    player.AutomationId = "movie_player"
    page = node("Document", "", player)
    page.GetValuePattern = lambda: SimpleNamespace(Value=url)
    page.AutomationId = ""
    monkeypatch.setattr(media_controls, "_document", lambda *_: page)
    monkeypatch.setattr(
        media_controls,
        "_player_status",
        Mock(side_effect=[None if n == "replaced" else (Mock(), "pause", n) for n in elapsed]),
    )
    activate = Mock()
    monkeypatch.setattr(media_controls, "_activate", activate)

    def wait(predicate, message, timeout):
        for _ in range(3):
            if result := predicate():
                return result
        raise DesktopError(message)

    p = MediaPlayer(Mock())
    p.desktop.wait = wait
    p.check = Mock()
    p.root = node("Document", "", link)
    p.origin = "www.youtube.com"
    request = MediaRequest("YouTube", "track", "Aeroplane")
    if success:
        assert p._play_video(request) == "YouTube playback verified"
    else:
        with pytest.raises(DesktopError, match="unconfirmed"):
            p._play_video(request)
    activate.assert_called_once()
    assert activate.call_args.args[1] is link


def test_in_app_media_uses_foreground_without_app_resolver(monkeypatch):
    enclave = PIIEnclave()
    assert desktop_steps("in this app play aeroplane", enclave, foreground=42) == [
        MediaRequest("this app", "track", "aeroplane", "", hwnd=42)
    ]
    assert desktop_steps("play aeroplane in app", enclave, foreground=42) == [
        MediaRequest("app", "track", "aeroplane", "", hwnd=42)
    ]
    assert desktop_steps("play aeroplane", enclave, foreground=42) == [
        MediaRequest("this app", "track", "aeroplane", "", hwnd=42)
    ]

    link = video_link("Paal Dabba - Aeroplane", "https://www.youtube.com/watch?v=abcdefghijk")
    doc = node("Document", "", link)
    doc.GetValuePattern = lambda: SimpleNamespace(Value="https://www.youtube.com/")
    win = node("Window", "YouTube - Chrome", doc)
    win.NativeWindowHandle = 42
    desktop = SimpleNamespace(
        auto=SimpleNamespace(ControlFromHandle=lambda hwnd: win if hwnd == 42 else None),
        hwnd=0,
        check=lambda: None,
    )
    monkeypatch.setattr(
        media_controls,
        "_document",
        lambda w, origin: doc if w is win and origin == "www.youtube.com" else None,
    )
    monkeypatch.setattr(
        media_controls.DesktopAppResolver,
        "resolve_launch_plan",
        Mock(side_effect=AssertionError("Should not look up launcher for foreground app")),
    )
    player = MediaPlayer(desktop)
    player._search = Mock()
    player._open(MediaRequest("this app", "track", "aeroplane", "", hwnd=42))
    player._search.assert_not_called()
    player._open(MediaRequest("this app", "track", "relaxing music", "", hwnd=42))
    player._search.assert_called_once_with("relaxing music")
    assert player.root is doc
    assert player.origin == "www.youtube.com"
    assert desktop.hwnd == 42
