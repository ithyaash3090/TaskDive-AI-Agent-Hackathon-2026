"""Use a player's own search and transport controls. Never download media."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, quote, unquote, urlsplit

from taskdive.agents.app_controls import (
    _activate,
    _bind,
    _bind_web,
    _browser_page,
    _check_root,
    _document,
    _memory,
    _name,
    _origin,
    _refreshable,
    _scan,
    _search_page,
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
from taskdive.agents.desktop_plan import APPS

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
_VERB = r"(?:play|watch|start playing|resume|pause|skip|next|previous|mute|unmute|shuffle|turn (?:on|off) shuffle)"
_SPOTIFY = "open.spotify.com"
_YOUTUBE = "www.youtube.com"
_FOREGROUND_APPS = frozenset(
    {
        "this app",
        "this window",
        "the current app",
        "the current window",
        "current app",
        "current window",
        "this tab",
        "app",
    }
)


@dataclass(frozen=True, repr=False)
class MediaRequest:
    app: str
    action: str
    title: str = ""
    artist: str = ""
    hwnd: int | None = None
    browser: str = ""


def parse_media(command, *, foreground=None):
    text = POLITE.sub("", command.strip())
    # Preserve a final playback instruction instead of treating it as query text.
    text = re.sub(
        r"\b(?:search(?: for)?|find|look up) (.+?),? (?:and then|then|and) (?:play|watch)"
        r"(?: it| that| the (?:song|track|video))?(?= (?:on|in|using|via) [\w .-]+$|[.!?]?$)",
        r"play \1",
        text,
        flags=re.I,
    )
    text = re.sub(r"\b(?:search|find) and play ", "play ", text, flags=re.I)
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
    browser = ""
    browser_name = next(
        (
            name
            for name in ("chrome", "edge", "firefox", "brave")
            if app.casefold() in APPS[name]
        ),
        None,
    )
    # Keep the requested player in the named browser.
    if browser_name and (
        site := re.fullmatch(
            r"(.+?) (?:on|in|using) (youtube|spotify)(?: web)?[.!?]?", task, re.I
        )
    ):
        browser = browser_name
        task, app = site[1], site[2]
    if re.fullmatch(r"whats\s?app?(?: web)?", app, re.I):
        return None
    hwnd = None
    if app.casefold() in _FOREGROUND_APPS:
        if not foreground:
            raise RejectedCommand("Focus the application before opening TaskDive.")
        hwnd = foreground
    elif (
        not command.isprintable()
        or len(command) > 800
        or not is_safe_app_launch_target(app)
        or NON_REQUEST.search(app)
        or re.search(r"\b(?:and|then)\b", app, re.I)
        or re.match(r"^(?:can|could|should) i\b", command.strip(), re.I)
    ):
        raise RejectedCommand("Specify one installed media app.")
    if not command.isprintable() or len(command) > 800 or re.match(
        r"^(?:can|could|should) i\b", command.strip(), re.I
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
        "unpause": "play",
        "skip": "next",
        "next song": "next",
        "prev": "previous",
        "prev song": "previous",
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
        return MediaRequest(app, simple, hwnd=hwnd, browser=browser)
    play = re.fullmatch(
        r'(?:play|watch|start playing) (?:(?:(?:the|a) )?(?:song|track|video) (?:called |named )?)?(?:"([^"]+)"|“([^”]+)”|(.+?))(?: by (.+))?',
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
    return MediaRequest(app, "track", title, artist, hwnd=hwnd, browser=browser)


def _usable(c):
    return c.IsEnabled and not c.IsOffscreen


def _transport_label(control):
    # Accessible media labels often include the keyboard shortcut, e.g. Pause (k).
    return re.sub(
        r"\s+(?:\((?:[a-z]|shift\+[a-z]|space)\)|keyboard shortcut (?:shift\+)?[a-z])$",
        "",
        _name(control.Name),
    )


def _button(root, labels):
    return next(
        (
            c
            for c in _scan(root)
            if c.ControlTypeName == "ButtonControl"
            and _transport_label(c) in labels
            and _usable(c)
        ),
        None,
    )


def _video_id(url):
    if not url or _origin(url) != _YOUTUBE:
        return None
    parsed = urlsplit(url)
    ids = parse_qs(parsed.query).get("v", [])
    if parsed.path == "/watch" and len(ids) == 1 and re.fullmatch(r"[\w-]{11}", ids[0]):
        return ids[0]
    return None


def _words(text):
    return " ".join(re.findall(r"[^\W_]+", text.casefold()))


def _video_score(label, req):
    """Prefer the original release. Never pick an unrelated first result."""
    title, artist = _words(req.title), _words(req.artist)
    title = re.sub(r" (?:song|track|video)$", "", title)
    label = re.sub(r"\s+\d+ (?:hours?|minutes?|seconds?)\b.*$", "", label, flags=re.I)
    normalized = _words(label)
    if not title or normalized.startswith(("mix ", "playlist ", "sponsored ")):
        return 0
    requested = f" {title} {artist} "
    if any(
        f" {word} " in f" {normalized} " and f" {word} " not in requested
        for word in (
            "cover",
            "reaction",
            "karaoke",
            "tutorial",
            "remix",
            "sped up",
            "slowed",
        )
    ):
        return 0
    if artist and f" {artist} " not in f" {normalized} ":
        return 0
    if f" {title} " not in f" {normalized} ":
        return 0
    core = re.sub(
        r"\s+(?:(?:official )?(?:music )?(?:video|audio|lyrics?|lyric video)|hd|4k)$",
        "",
        normalized,
    )
    exact = core in {title, f"{artist} {title}", f"{title} {artist}"}
    if not exact and len(title.split()) == 1:
        # A single word should identify a title, not just appear in a longer one.
        segments = re.split(r"\s+[-–—|]\s+|\s*[\[(]", label)
        if title not in {_words(part) for part in segments} and not re.match(
            rf"^{re.escape(title)} (?:song|lyrics?|official|music video|video)\b",
            normalized,
        ):
            return 0
    return (
        1
        + 4 * exact
        + 2 * ("official" in normalized.split())
        - int("live" in normalized.split())
    )


def _video_link(root, req, check):
    best = None
    score = 0
    for node in _scan(root, check=check):
        if node.ControlTypeName != "HyperlinkControl" or not _usable(node):
            continue
        value = node.GetValuePattern()
        video = _video_id(value.Value) if value else None
        if not video:
            continue
        rank = _video_score(node.Name, req)
        if rank and getattr(node, "AutomationId", "") == "video-title":
            rank += 10
        if rank > score:
            best, score = (node, video), rank
    return best


@_refreshable
def _player_status(player):
    """Return the play control and elapsed content time. An ad also shows Pause."""
    classes = player.ClassName.split()
    ad = "ad-showing" in classes or "ad-interrupting" in classes
    button = None
    elapsed = None
    for node in _scan(player, 400):
        if (
            node.ControlTypeName == "ButtonControl"
            and "ytp-play-button" in node.ClassName.split()
        ):
            if _usable(node):
                button = node
        elif (
            not ad
            and node.ControlTypeName == "SliderControl"
            and "ytp-progress-bar" in node.ClassName.split()
        ):
            position = node.GetRangeValuePattern()
            if position and position.Maximum > 0:
                elapsed = position.Value
    if button:
        return button, _transport_label(button), elapsed
    return None


def _track_button(root, req):
    """Bind title, artist and play button to the same result, ignoring the global Play button."""
    title, artist = _name(req.title), _name(req.artist)

    def named_play(label):
        prefix = "play " + title + " by "
        if not label.startswith(prefix):
            return False
        credit = label[len(prefix) :]
        return not artist or artist == credit or artist in re.split(r", | and ", credit)

    for row in _scan(root):
        if row.ControlTypeName == "ButtonControl" and _usable(row):
            label = _name(row.Name)
            if named_play(label) or (not artist and label == "play " + title):
                return row
            continue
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
            if named_play(label):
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
        _activate(self.desktop, button, self.check)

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
        field.SetFocus()
        self.check()
        v.SetValue(query)
        self.desktop.wait(
            lambda: v.Value == query, "Couldn’t verify player search text."
        )
        self.check()
        if not field.HasKeyboardFocus or field.IsPassword or v.Value != query:
            raise DesktopError("The player’s search field lost focus.")
        self.auto.SendKeys("{Enter}", waitTime=0.05)

    def _open(self, req):
        query = " ".join(part for part in (req.title, req.artist) if part)
        self.origin = None
        if req.hwnd is not None or req.app.casefold() in _FOREGROUND_APPS:
            self.desktop.check()
            window = (
                self.auto.ControlFromHandle(req.hwnd)
                if req.hwnd is not None
                else self.auto.GetForegroundControl()
            )
            if not window or not getattr(window, "NativeWindowHandle", 0):
                raise DesktopError("Focus the player window before retrying.")
            self.desktop.hwnd = window.NativeWindowHandle
            if doc := _document(window, _YOUTUBE):
                self.origin = _YOUTUBE
                self.root = doc
            elif doc := _document(window, _SPOTIFY):
                self.origin = _SPOTIFY
                self.root = doc
            else:
                self.root = window
            self.check()
            self.memory = _memory(self.desktop, self.origin)
            if query:
                if (
                    self.origin == _YOUTUBE
                    and _video_link(self.root, req, self.desktop.check) is not None
                ):
                    return
                self._search(query)
            return
        name = {
            "yt": "youtube",
            "ytube": "youtube",
            "utube": "youtube",
            "spoti": "spotify",
        }.get(req.app.casefold(), req.app.casefold())
        if name == "youtube" and req.action == "track":
            # A YouTube app shortcut may resolve to an unscoped browser window.
            name = "youtube.com"
        try:
            if req.browser:
                site = "youtube.com" if name.startswith("youtube") else "Spotify Web"
                plan = _browser_page(req.browser, site)
            else:
                plan = DesktopAppResolver().resolve_launch_plan(name)
        except AppLaunchError as exc:
            raise DesktopError("Install the player or sign in to its web app.") from exc
        if plan.kind == "browser_url":
            self.origin = _origin(plan.url)
            if self.origin == _YOUTUBE and query:
                self.root = _search_page(self.desktop, plan, query)
            elif self.origin == _SPOTIFY and query:
                url = (
                    plan.url.rstrip("/")
                    + "/search/"
                    + quote(query, safe="")
                    + "/tracks"
                )
                plan = plan.model_copy(update={"args": [url]})
                path = urlsplit(url).path
                self.root = _bind_web(
                    self.desktop,
                    plan,
                    new_page=True,
                    matches=lambda current: (
                        unquote(urlsplit(current).path) == unquote(path)
                    ),
                )
            else:
                self.root = _bind_web(self.desktop, plan)
        else:
            self.root = _bind(self.desktop, name, plan=plan)
        self.check()
        self.memory = _memory(self.desktop, self.origin)
        if query and self.origin not in {_SPOTIFY, _YOUTUBE}:
            self._search(query)

    def _play_video(self, req):
        @_refreshable
        def find():
            self.check()
            return _video_link(self.root, req, self.desktop.check)

        link, video = self.desktop.wait(
            find, "No matching video visible. Include the song and artist.", 10
        )

        def check_result():
            self.check()
            if _video_id(link.GetValuePattern().Value) != video:
                raise DesktopError("The selected result changed.")

        _activate(self.desktop, link, check_result)

        @_refreshable
        def watch_page():
            self.desktop.check()
            window = self.auto.ControlFromHandle(self.desktop.hwnd)
            doc = _document(window, self.origin)
            if doc and _video_id(doc.GetValuePattern().Value) == video:
                return doc
            return None

        self.root = self.desktop.wait(
            watch_page, "The requested video didn’t open.", 12
        )

        def verify_page():
            self.check()
            if _video_id(self.root.GetValuePattern().Value) != video:
                raise DesktopError("Video changed before playback could be confirmed.")

        message = "Video opened but playback unconfirmed. Check the player."

        @_refreshable
        def find_player():
            verify_page()
            return next(
                (
                    c
                    for c in _scan(self.root, check=self.desktop.check)
                    if c.AutomationId == "movie_player"
                ),
                None,
            )

        player = self.desktop.wait(find_player, message, 10)

        @_refreshable
        def status():
            nonlocal player
            verify_page()
            # A transition from an ad to the video can replace the player.
            # Reacquire it on the same verified watch page without replaying.
            current = _player_status(player) if player else None
            if current is None:
                player = find_player()
            return current

        button, label, _ = self.desktop.wait(status, message, 10)
        if label == "play":
            _activate(self.desktop, button, verify_page)

        first = None

        def advancing():
            nonlocal first
            current = status()
            if current is None:
                return False
            _, label, elapsed = current
            if elapsed is None or label != "pause":
                first = None
            elif first is None or elapsed < first:
                first = elapsed
            elif elapsed > first:
                verify_page()
                return True
            return False

        self.desktop.wait(advancing, message, 65)
        return "YouTube playback verified"

    def perform(self, req):
        self._open(req)
        if self.origin == _YOUTUBE and req.action == "track":
            return self._play_video(req)

        @_refreshable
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
                    and _transport_label(c) in choices
                ):
                    buttons.setdefault(_transport_label(c), []).append(c)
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
        label = _transport_label(button)
        already_playing = req.action == "track" and bool(_button(self.root, {"pause"}))
        before = self.desktop.frame() if req.action != "track" else None
        self._invoke(button)
        if req.action == "track":

            @_refreshable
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
        inverse = {"pause": "play", "play": "pause", "mute": "unmute", "unmute": "mute"}
        if req.action in inverse and label != "play/pause":

            @_refreshable
            def switched():
                self.check()
                return _button(self.root, _TRANSPORT[inverse[req.action]])

            self.desktop.wait(switched, "Couldn’t confirm the new player state.")
        else:
            self.desktop.wait_for_change(
                before, "Player control had no visible effect."
            )
        self.memory.remember(req.action, label)
        return "Playback control invoked"
