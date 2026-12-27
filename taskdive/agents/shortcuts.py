"""Safe desktop keyboard shortcut catalog and parser for active or named apps."""

from __future__ import annotations

from dataclasses import dataclass
import re

from taskdive.agents.app_launcher import catalog_app_aliases, is_safe_app_launch_target
from taskdive.agents.desktop_language import (
    NON_REQUEST,
    POLITE,
    QUESTION,
    RejectedCommand,
)
from taskdive.agents.desktop_plan import APPS


@dataclass(frozen=True)
class ShortcutRequest:
    keys: str
    label: str
    app: str | None = None
    launch: bool = False
    hwnd: int | None = None
    is_global: bool = False


@dataclass(frozen=True)
class ShortcutSequence:
    steps: tuple[ShortcutRequest, ...]


FORBIDDEN_HOTKEYS = frozenset(
    {
        "ctrl+alt+delete",
        "ctrl+alt+del",
        "alt+sysrq",
        "win+l",
        "shift+delete",
        "shift+del",
    }
)

# Keys allowed cleanly across TaskDive desktop sessions (explicit + phrase aliases).
EXPLICIT_SHORTCUTS: dict[str, tuple[str, bool]] = {
    "ctrl+s": ("Save", False),
    "ctrl+shift+s": ("Save As", False),
    "ctrl+o": ("Open file dialog", False),
    "ctrl+n": ("New document", False),
    "ctrl+p": ("Print", False),
    "ctrl+w": ("Close tab", False),
    "ctrl+f4": ("Close document", False),
    "ctrl+c": ("Copy", False),
    "ctrl+x": ("Cut", False),
    "ctrl+v": ("Paste", False),
    "ctrl+shift+v": ("Paste plain text", False),
    "ctrl+a": ("Select all", False),
    "ctrl+z": ("Undo", False),
    "ctrl+y": ("Redo", False),
    "ctrl+shift+z": ("Redo", False),
    "ctrl+b": ("Bold", False),
    "ctrl+i": ("Italic", False),
    "ctrl+u": ("Underline", False),
    "ctrl+f": ("Find", False),
    "ctrl+h": ("Find and replace", False),
    "ctrl+g": ("Find next", False),
    "ctrl+k": ("Insert link", False),
    "ctrl+l": ("Address bar", False),
    "ctrl+d": ("Bookmark", False),
    "ctrl+/": ("Toggle comment", False),
    "ctrl+t": ("New tab", False),
    "ctrl+shift+t": ("Reopen closed tab", False),
    "ctrl+tab": ("Next tab", False),
    "ctrl+shift+tab": ("Previous tab", False),
    "ctrl+shift+n": ("New private window", False),
    "ctrl+r": ("Refresh", False),
    "f5": ("Refresh", False),
    "ctrl+f5": ("Hard reload", False),
    "ctrl+=": ("Zoom in", False),
    "ctrl++": ("Zoom in", False),
    "ctrl+-": ("Zoom out", False),
    "ctrl+0": ("Reset zoom", False),
    "f11": ("Toggle fullscreen", False),
    "alt+left": ("Back", False),
    "alt+right": ("Forward", False),
    "alt+f4": ("Close window", False),
    "alt+tab": ("Switch window", True),
    "alt+shift+tab": ("Previous window", True),
    "win+d": ("Show desktop", True),
    "win+m": ("Minimize all windows", True),
    "win+shift+m": ("Restore minimized windows", True),
    "win+e": ("Open File Explorer", True),
    "win+v": ("Clipboard history", True),
    "win+.": ("Emoji picker", True),
    "win+tab": ("Task view", True),
    "win+shift+s": ("Snipping tool", True),
    "win+up": ("Maximize window", False),
    "win+down": ("Minimize window", False),
    "win+left": ("Snap left", False),
    "win+right": ("Snap right", False),
    "ctrl+shift+esc": ("Task Manager", True),
    "f2": ("Rename", False),
    "alt+enter": ("Properties", False),
    "esc": ("Escape", False),
    "enter": ("Enter", False),
    "tab": ("Tab", False),
    "home": ("Home", False),
    "end": ("End", False),
    "pageup": ("Page up", False),
    "pagedown": ("Page down", False),
    **{f"ctrl+{n}": (f"Switch to tab {n}", False) for n in range(1, 10)},
}

PHRASE_SHORTCUTS: dict[str, tuple[str, ...]] = {
    "save": ("ctrl+s",),
    "save file": ("ctrl+s",),
    "save this file": ("ctrl+s",),
    "save the file": ("ctrl+s",),
    "save document": ("ctrl+s",),
    "save the document": ("ctrl+s",),
    "save note": ("ctrl+s",),
    "save changes": ("ctrl+s",),
    "save this": ("ctrl+s",),
    "save as": ("ctrl+shift+s",),
    "save file as": ("ctrl+shift+s",),
    "copy": ("ctrl+c",),
    "copy this": ("ctrl+c",),
    "copy that": ("ctrl+c",),
    "copy text": ("ctrl+c",),
    "copy selection": ("ctrl+c",),
    "copy all": ("ctrl+a", "ctrl+c"),
    "cut": ("ctrl+x",),
    "cut this": ("ctrl+x",),
    "cut that": ("ctrl+x",),
    "cut text": ("ctrl+x",),
    "cut selection": ("ctrl+x",),
    "paste": ("ctrl+v",),
    "paste it": ("ctrl+v",),
    "paste that": ("ctrl+v",),
    "paste text": ("ctrl+v",),
    "paste here": ("ctrl+v",),
    "paste plain text": ("ctrl+shift+v",),
    "paste without formatting": ("ctrl+shift+v",),
    "select all": ("ctrl+a",),
    "highlight all": ("ctrl+a",),
    "select everything": ("ctrl+a",),
    "highlight everything": ("ctrl+a",),
    "undo": ("ctrl+z",),
    "undo that": ("ctrl+z",),
    "redo": ("ctrl+y",),
    "redo that": ("ctrl+y",),
    "bold": ("ctrl+b",),
    "italic": ("ctrl+i",),
    "underline": ("ctrl+u",),
    "find": ("ctrl+f",),
    "find text": ("ctrl+f",),
    "find in page": ("ctrl+f",),
    "search in page": ("ctrl+f",),
    "replace": ("ctrl+h",),
    "find and replace": ("ctrl+h",),
    "print": ("ctrl+p",),
    "print file": ("ctrl+p",),
    "print page": ("ctrl+p",),
    "print document": ("ctrl+p",),
    "refresh": ("ctrl+r",),
    "reload": ("ctrl+r",),
    "refresh page": ("ctrl+r",),
    "reload page": ("ctrl+r",),
    "hard refresh": ("ctrl+f5",),
    "hard reload": ("ctrl+f5",),
    "fullscreen": ("f11",),
    "full screen": ("f11",),
    "toggle fullscreen": ("f11",),
    "close window": ("alt+f4",),
    "close this window": ("alt+f4",),
    "close current window": ("alt+f4",),
    "close active window": ("alt+f4",),
    "reopen closed tab": ("ctrl+shift+t",),
    "reopen tab": ("ctrl+shift+t",),
    "restore closed tab": ("ctrl+shift+t",),
    "undo close tab": ("ctrl+shift+t",),
    "incognito": ("ctrl+shift+n",),
    "incognito window": ("ctrl+shift+n",),
    "new incognito window": ("ctrl+shift+n",),
    "private window": ("ctrl+shift+n",),
    "new private window": ("ctrl+shift+n",),
    "bookmark": ("ctrl+d",),
    "bookmark page": ("ctrl+d",),
    "bookmark this page": ("ctrl+d",),
    "address bar": ("ctrl+l",),
    "focus address bar": ("ctrl+l",),
    "go back": ("alt+left",),
    "browser back": ("alt+left",),
    "go forward": ("alt+right",),
    "browser forward": ("alt+right",),
    "show desktop": ("win+d",),
    "go to desktop": ("win+d",),
    "minimize all windows": ("win+d",),
    "clipboard history": ("win+v",),
    "open clipboard history": ("win+v",),
    "emoji picker": ("win+.",),
    "open emoji picker": ("win+.",),
    "task view": ("win+tab",),
    "show all windows": ("win+tab",),
    "snipping tool": ("win+shift+s",),
    "take screenshot": ("win+shift+s",),
    "screen snip": ("win+shift+s",),
    "switch window": ("alt+tab",),
    "next window": ("alt+tab",),
    "rename": ("f2",),
    "rename file": ("f2",),
    "rename item": ("f2",),
    "rename folder": ("f2",),
    "properties": ("alt+enter",),
    "show properties": ("alt+enter",),
    "new tab": ("ctrl+t",),
    "next tab": ("ctrl+tab",),
    "previous tab": ("ctrl+shift+tab",),
    "close tab": ("ctrl+w",),
}

_MOD_ALIASES = {
    "ctrl": "ctrl",
    "ctlr": "ctrl",
    "cntl": "ctrl",
    "control": "ctrl",
    "cmd": "ctrl",
    "command": "ctrl",
    "alt": "alt",
    "opt": "alt",
    "option": "alt",
    "shift": "shift",
    "shft": "shift",
    "win": "win",
    "windows": "win",
    "super": "win",
    "meta": "win",
}

_KEY_ALIASES = {
    "escape": "esc",
    "return": "enter",
    "plus": "=",
    "equal": "=",
    "equals": "=",
    "minus": "-",
    "dash": "-",
    "pgup": "pageup",
    "pgdn": "pagedown",
    "period": ".",
    "dot": ".",
    "slash": "/",
    "del": "delete",
}

_EXPLICIT_KEY_RE = re.compile(
    r"^(?:(?:press|hit|send|use|run|do|trigger)(?: the)?(?: shortcut| hotkey| keys?)? )?"
    r"(?P<combo>.+?)(?: (?:shortcut|hotkey|key))?$",
    re.I,
)
_APP_LEAD_RE = re.compile(
    r"^(?:(?P<verb>open|launch|start|switch to|focus|go to|in|on)\s+)?(?P<app>.+?)"
    r"(?:,\s*|\s+(?:and then|and|then)\s+|\s+)(?P<body>.+)$",
    re.I,
)
_APP_TRAIL_RE = re.compile(
    r"^(?P<body>.+?)\s+(?:in|on|inside|for)\s+(?P<app>.+?)$",
    re.I,
)


def _known_apps() -> dict[str, str]:
    aliases: dict[str, str] = {}
    for canonical, names in APPS.items():
        aliases[canonical] = canonical
        for name in names:
            aliases[name.lower()] = canonical
    for key, names in catalog_app_aliases().items():
        aliases.setdefault(key.lower(), key)
        for name in names:
            aliases.setdefault(name.lower(), key)
    return aliases


def normalize_hotkey(raw: str) -> str | None:
    """Normalize keystrokes like 'ctlr + s' or 'alt f4' into canonical form."""
    text = raw.strip().lower().replace("＋", "+").replace("−", "-")
    if not text:
        return None
    m = _EXPLICIT_KEY_RE.fullmatch(text)
    if not m:
        return None
    body = m.group("combo").strip()
    if "+" in body:
        parts = [p.strip() for p in body.split("+") if p.strip()]
    else:
        parts = body.split()
    if not parts or len(parts) > 4:
        return None

    mods: list[str] = []
    key: str | None = None
    had_explicit_action_prefix = bool(
        re.match(r"^(?:press|hit|send|use|trigger)\b", text)
    )
    for part in parts:
        if part in _MOD_ALIASES:
            mod = _MOD_ALIASES[part]
            if mod not in mods:
                mods.append(mod)
        else:
            mapped = _KEY_ALIASES.get(part, part)
            if key is not None:
                return None
            key = mapped

    if key is None:
        return None
    if (
        not mods
        and key in {"esc", "enter", "tab", "home", "end", "pageup", "pagedown"}
        and not had_explicit_action_prefix
    ):
        return None
    order = {"ctrl": 0, "alt": 1, "shift": 2, "win": 3}
    mods.sort(key=order.__getitem__)
    combo = "+".join([*mods, key])
    if combo in FORBIDDEN_HOTKEYS:
        raise RejectedCommand("That system shortcut is blocked for safety.")
    if combo == "ctrl++":
        combo = "ctrl+="
    return combo if combo in EXPLICIT_SHORTCUTS else None


def _parse_clause(
    clause: str, *, app: str | None = None, launch: bool = False, hwnd: int | None = None
) -> list[ShortcutRequest] | None:
    cleaned = clause.strip(" ,.!?").lower()
    if not cleaned:
        return None
    if combo := normalize_hotkey(cleaned):
        label, is_global = EXPLICIT_SHORTCUTS[combo]
        return [
            ShortcutRequest(
                keys=combo,
                label=label,
                app=app,
                launch=launch,
                hwnd=None if (app or is_global) else hwnd,
                is_global=is_global,
            )
        ]
    phrase = re.sub(
        r"^(?:press|hit|send|do|run)\s+", "", cleaned, flags=re.I
    ).strip()
    if phrase in PHRASE_SHORTCUTS:
        reqs: list[ShortcutRequest] = []
        for idx, combo in enumerate(PHRASE_SHORTCUTS[phrase]):
            label, is_global = EXPLICIT_SHORTCUTS[combo]
            reqs.append(
                ShortcutRequest(
                    keys=combo,
                    label=label,
                    app=app if idx == 0 else None,
                    launch=launch if idx == 0 else False,
                    hwnd=None if (app or is_global) else hwnd,
                    is_global=is_global,
                )
            )
        return reqs
    return None


def _parse_clauses(
    body: str, *, app: str | None = None, launch: bool = False, hwnd: int | None = None
) -> list[ShortcutRequest] | None:
    if whole := _parse_clause(body, app=app, launch=launch, hwnd=hwnd):
        return whole
    parts = [
        p.strip()
        for p in re.split(r"\s*(?:,\s*(?:and )?then |;|\s+(?:and then|then|and)\s+)\s*", body, flags=re.I)
        if p.strip()
    ]
    if not parts or len(parts) > 6:
        return None
    out: list[ShortcutRequest] = []
    for idx, part in enumerate(parts):
        items = _parse_clause(
            part,
            app=app if idx == 0 else None,
            launch=launch if idx == 0 else False,
            hwnd=hwnd,
        )
        if not items:
            return None
        out.extend(items)
    return out


def parse_shortcut(
    command: str,
    *,
    foreground: int | None = None,
) -> ShortcutRequest | ShortcutSequence | None:
    """Resolve explicit key shortcuts and common hotkey phrases quickly."""
    if not command or len(command) > 240 or not command.isprintable():
        return None
    if any(q in command for q in ('"', "“", "”")):
        return None
    stripped = command.strip(" ,.!?").replace("’", "'")
    clean = POLITE.sub("", stripped).strip()
    lower = clean.lower()
    if (
        not clean
        or QUESTION.search(lower)
        or NON_REQUEST.search(lower)
        or re.match(r"^(?:can|could|may|should) i\b", lower)
    ):
        return None

    direct = _parse_clauses(clean, hwnd=foreground)
    if direct:
        return direct[0] if len(direct) == 1 else ShortcutSequence(tuple(direct))

    apps = _known_apps()
    if trail := _APP_TRAIL_RE.fullmatch(clean):
        raw_app = re.sub(r"^(?:the|my|active|current)\s+", "", trail.group("app").strip().lower())
        raw_app = re.sub(r"\s+(?:app|application|window)$", "", raw_app)
        if raw_app in apps and is_safe_app_launch_target(raw_app):
            res = _parse_clauses(
                trail.group("body"), app=apps[raw_app], launch=False, hwnd=foreground
            )
            if res:
                return res[0] if len(res) == 1 else ShortcutSequence(tuple(res))

    if lead := _APP_LEAD_RE.fullmatch(clean):
        verb = (lead.group("verb") or "").lower()
        raw_app = re.sub(r"^(?:the|my|active|current)\s+", "", lead.group("app").strip().lower())
        raw_app = re.sub(r"\s+(?:app|application|window)$", "", raw_app)
        if raw_app in apps and is_safe_app_launch_target(raw_app):
            launch = verb in {"open", "launch", "start"}
            res = _parse_clauses(
                lead.group("body"), app=apps[raw_app], launch=launch, hwnd=foreground
            )
            if res:
                return res[0] if len(res) == 1 else ShortcutSequence(tuple(res))

    return None
