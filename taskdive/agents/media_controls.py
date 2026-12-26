"""Use a player's own search and transport controls. Never download media."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit

from taskdive.agents.app_controls import (
    _bind,
    _bind_web,
    _check_root,
    _memory,
    _name,
    _origin,
)
from taskdive.agents.app_launcher import (
    AppLaunchError,
    DesktopAppResolver,
    is_safe_app_launch_target,
)
from taskdive.agents.desktop_language import (
    DesktopError,
    NON_REQUEST,
    POLITE,
    RejectedCommand,
)

_TRANSPORT = {
    "play": ("play", "resume", "play/pause"),
    "pause": ("pause", "pause playback", "play/pause"),
    "next": ("next", "next track", "next song", "skip to next", "skip forward"),
    "previous": ("previous", "previous track", "previous song", "skip to previous"),
    "mute": ("mute", "mute audio"),
    "unmute": ("unmute", "unmute audio"),
    "shuffle": ("enable shuffle", "turn on shuffle"),
    "unshuffle": ("disable shuffle", "turn off shuffle"),
}
_VERB = r"(?:play|start playing|resume|pause|skip|next|previous|mute|unmute|shuffle|turn (?:on|off) shuffle)"
_SPOTIFY = "open.spotify.com"


@dataclass(frozen=True, repr=False)
class MediaRequest:
    app: str
    action: str
    title: str = ""
    artist: str = ""


def parse_media(command):
    text = POLITE.sub("", command.strip())
    m = re.fullmatch(
        rf"(?:open|start|launch) (.+?)(?:,? (?:and then|and|then) |, )({_VERB}\b.*)",
        text,
        re.I,
    ) or re.fullmatch(rf"(?:in|on|using) (.+?)[, ]+({_VERB}\b.*)", text, re.I)
    if m:
        app, task = m.groups()
    elif m := re.fullmatch(
        rf"({_VERB}\b.*) (?:on|in|using|with|via) (.+?)", text, re.I
    ):
        task, app = m.groups()
    else:
        return None
    app = app.strip(" .!?")
    if re.fullmatch(r"whats\s?app?(?: web)?", app, re.I):
        return None
    if (
        not command.isprintable()
        or len(command) > 800
        or not is_safe_app_launch_target(app)
        or NON_REQUEST.search(app)
        or re.search(r"\b(?:and|then)\b", app, re.I)
        or re.match(r"^(?:can|could|should) i\b", command.strip(), re.I)
    ):
        raise RejectedCommand("Specify one installed media app.")
    task = re.sub(r" +please[.!?]?$", "", task, flags=re.I)
    simple = re.sub(
        r" (?:the )?(?:music|playback|track|song|audio)$",
        "",
        task.casefold().rstrip(" .!?"),
    )
    simple = {
        "resume": "play",
        "skip": "next",
        "skip to next": "next",
        "skip to the next": "next",
        "play next": "next",
        "play the next": "next",
        "play previous": "previous",
        "play the previous": "previous",
        "turn on shuffle": "shuffle",
        "turn off shuffle": "unshuffle",
    }.get(simple, simple)
    if simple in _TRANSPORT:
        return MediaRequest(app, simple)
    play = re.fullmatch(
        r'(?:play|start playing) (?:(?:the )?(?:song|track) )?(?:"([^"]+)"|“([^”]+)”|(.+?))(?: by (.+))?',
        task,
        re.I,
    )
    if not play or re.search(
        r"\b(?:then|and (?:send|click|delete|open|play))\b", task, re.I
    ):
        raise RejectedCommand("Use Play followed by a song and optional artist.")
    title = (play[1] or play[2] or play[3]).strip()
    artist = (play[4] or "").strip(' "')
    if not title or len(title) > 240 or len(artist) > 150 or '"' in title:
        raise RejectedCommand("Specify one song title and artist.")
    return MediaRequest(app, "track", title, artist)


def _scan(root, limit=800):
    """Breadth first so a long library won't hide the toolbar or search box."""
    queue = deque([root])
    while queue and limit:
        node = queue.popleft()
        limit -= 1
        yield node
        if (
            node is not root
            and root.ControlTypeName == "DocumentControl"
            and node.ControlTypeName == "DocumentControl"
        ):
            continue
        if node.ControlTypeName not in {
            "ImageControl",
            "TextControl",
            "EditControl",
            "ButtonControl",
            "HyperlinkControl",
        }:
            queue.extend(node.GetChildren())


def _usable(c):
    return c.IsEnabled and not c.IsOffscreen


def _button(root, labels):
    return next(
        (
            c
            for c in _scan(root)
            if c.ControlTypeName == "ButtonControl"
            and _name(c.Name) in labels
            and _usable(c)
        ),
        None,
    )


def _track_button(root, req):
    """Bind title, artist and play button to the same result, ignoring the global Play button."""
    title, artist = _name(req.title), _name(req.artist)
    for row in _scan(root, 650):
        if (
            row.ControlTypeName not in {"DataItemControl", "ListItemControl"}
            or row.IsOffscreen
        ):
            continue
        if (
            row.ControlTypeName == "DataItemControl"
            and row.LocalizedControlType not in ("row", "data item")
        ):
            continue
        if row.Name and title not in _name(row.Name):
            continue
        children = list(_scan(row, 60))
        labels = [
            _name(c.Name)
            for c in children
            if c.ControlTypeName in {"HyperlinkControl", "TextControl"}
        ]
        for button in children:
            if button.ControlTypeName != "ButtonControl" or not _usable(button):
                continue
            label = _name(button.Name)
            if label.startswith("play " + title + " by "):
                credit = label[len("play " + title + " by ") :]
                if (
                    not artist
                    or artist in re.split(r", | & | and ", credit)
                    or artist == credit
                ):
                    return button
            if (
                label in {"play", "play " + title}
                and title in labels
                and (not artist or artist in labels)
            ):
                return button
    return None


class MediaPlayer:
    def __init__(self, desktop):
        self.desktop = desktop
        self.auto = desktop.auto

    def check(self):
        _check_root(self.desktop, self.root, self.origin)

    def _invoke(self, button):
        self.check()
        action = button.GetPattern(self.auto.PatternId.InvokePattern)
        if not action or not _usable(button):
            raise DesktopError("Player does not expose this control.")
        self.check()
        if action.Invoke() is False:
            raise DesktopError("The player rejected the request.")

    def _search(self, query):
        def search_field():
            self.check()
            return next(
                (
                    c
                    for c in _scan(self.root)
                    if c.ControlTypeName == "EditControl"
                    and _usable(c)
                    and not c.IsPassword
                    and re.search(
                        r"\b(?:search|what do you want to play)\b", c.Name, re.I
                    )
                ),
                None,
            )

        field = search_field()
        if not field:
            button = _button(self.root, {"search", "open search"})
            if button:
                self._invoke(button)
            field = self.desktop.wait(
                search_field, "Open the player’s search view and try again."
            )
        v = field.GetValuePattern()
        if not v or v.IsReadOnly:
            raise DesktopError("No writable player search box.")
        self.check()
        v.SetValue(query)
        self.desktop.wait(
            lambda: v.Value == query, "Couldn’t verify player search text."
        )
        self.check()

    def _open(self, req):
        name = req.app.casefold()
        query = " ".join(part for part in (req.title, req.artist) if part)
        try:
            plan = DesktopAppResolver().resolve_launch_plan(name)
        except AppLaunchError as exc:
            raise DesktopError("Install the player or sign in to its web app.") from exc
        self.origin = None
        if plan.kind == "browser_url":
            self.origin = _origin(plan.url)
            if self.origin == _SPOTIFY and query:
                url = (
                    plan.url.rstrip("/")
                    + "/search/"
                    + quote(query, safe="")
                    + "/tracks"
                )
                plan = plan.model_copy(update={"args": [url]})
                self.root = _bind_web(self.desktop, plan, new_page=True)
                path = urlsplit(url).path

                def loaded():
                    self.check()
                    return unquote(
                        urlsplit(self.root.GetValuePattern().Value).path
                    ) == unquote(path)

                self.desktop.wait(
                    loaded, "Couldn’t verify the requested Spotify search.", 8
                )
            else:
                self.root = _bind_web(self.desktop, plan)
        else:
            self.root = _bind(self.desktop, name, plan=plan)
        self.check()
        self.memory = _memory(self.desktop, self.origin)
        if query and self.origin != _SPOTIFY:
            self._search(query)

    def perform(self, req):
        self._open(req)

        def find():
            self.check()
            if self.origin == _SPOTIFY and _button(self.root, {"log in", "sign in"}):
                raise DesktopError("Sign in to Spotify in this browser, then retry.")
            if req.action == "track":
                return _track_button(self.root, req)
            choices = self.memory.preferred(req.action, _TRANSPORT[req.action])
            buttons = {}
            for c in _scan(self.root):
                if (
                    c.ControlTypeName == "ButtonControl"
                    and _usable(c)
                    and _name(c.Name) in choices
                ):
                    buttons.setdefault(_name(c.Name), []).append(c)
            for label in choices:
                if label in buttons:
                    if len(buttons[label]) != 1:
                        raise DesktopError("Multiple player controls match.")
                    return buttons[label][0]
            return None

        button = self.desktop.wait(
            find,
            "No matching playable item or control. Check the title, artist and login.",
            10,
        )
        label = _name(button.Name)
        already_playing = req.action == "track" and bool(_button(self.root, {"pause"}))
        self._invoke(button)
        if req.action == "track":

            def started():
                self.check()
                labels = (
                    {label.replace("play ", "pause ", 1)} if label != "play" else set()
                )
                if not already_playing:
                    labels.add("pause")
                return _button(self.root, labels)

            self.desktop.wait(
                started, "Playback unconfirmed. Check the player before retrying.", 6
            )
            return "Play requested · Player shows Pause"
        self.memory.remember(req.action, label)
        return "Playback control invoked"
