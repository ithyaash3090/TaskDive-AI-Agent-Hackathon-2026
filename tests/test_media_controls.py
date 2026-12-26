"""Player matching and desktop skill memory, without launching apps."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from taskdive.agents.control_memory import ControlMemory
from taskdive.agents.desktop_language import DesktopError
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
