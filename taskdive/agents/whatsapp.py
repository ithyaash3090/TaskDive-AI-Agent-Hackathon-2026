"""Direct, single-recipient WhatsApp sends from the Windows Spotlight command bar."""

from __future__ import annotations

import ctypes
import re
import sys
import unicodedata
from collections import deque
from dataclasses import dataclass
from urllib.parse import urlsplit

from taskdive.agents.app_launcher import (
    AppLaunchError,
    DesktopAppResolver,
    execute_launch_resolution,
)
from taskdive.agents.desktop_language import DesktopError, RejectedCommand
from taskdive.agents.executor import _win32_send_unicode_text

_APP = r"(?:whats\s?app?(?: web)?|wapp|wp|wa)"
_PREFIX = re.compile(
    rf"^(?:(?:yo|hey|hi|bro|bruh|dude|fam|please|pls+|plz|(?:can|could) (?:you|u) (?:please )?)[:, ]+)*"
    rf"(?:(?:open|launch|start|go to|switch to|bring up|pull up|hop on|fire up) (?P<app>{_APP})(?:,? (?:and then|and|then) |, ))?"
    r"(?P<verb>send|dm|msg|message|txt|text|ping) +(?P<body>.+)$",
    re.I,
)
_SUFFIX = re.compile(rf" (?:in|on|via|using) (?:the )?({_APP})[.!?]?$", re.I)
_USAGE = "Try “Send hi to Alex Smith on WhatsApp”. Quote a message containing “to”."
_NARROW = "Several contacts may match. Add a surname or initials and try again."
_MISSING = "No matching WhatsApp contact. Check the saved name and try again."


@dataclass(frozen=True, repr=False)
class WhatsAppMessage:
    recipient: str
    text: str
    web: bool = False


def _words(name: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", name).casefold()
    return re.findall(r"[^\W_]+", normalized)


def parse_whatsapp(command: str) -> WhatsAppMessage | None:
    """Parse only explicit, complete sends. Never infer recipients or generate text."""
    cleaned = re.sub(
        r"[, ]+(?:rn|right now|plz|pls|please|fr|asap|quick|bro|dude)[.!?]*$",
        "",
        command.strip(),
        flags=re.I,
    )
    match = _PREFIX.fullmatch(cleaned)
    if not match:
        return None
    body = match["body"]
    suffix = _SUFFIX.search(body)
    app = match["app"] or (suffix and suffix[1])
    if not app:
        return None
    if len(command) > 800 or not command.isprintable():
        raise RejectedCommand(_USAGE)
    if suffix:
        body = body[: suffix.start()]
    verb = match["verb"].lower()
    quoted = re.fullmatch(r'(?:"([^"]+)"|“([^”]+)”|\'([^\']+)\') +to +(.+)', body, re.I)
    if quoted:
        message = quoted[1] or quoted[2] or quoted[3]
        name = quoted[4]
    else:
        parts = re.split(r" +to +", body, flags=re.I)
        if len(parts) == 2 and not body.startswith(('"', "“", "'")):
            message, name = parts
            if re.search(r"\b(?:and then|then send|and send)\b", message, re.I):
                raise RejectedCommand(_USAGE)
        elif (
            verb in {"dm", "msg", "message", "txt", "text", "ping"}
            and not body.startswith(('"', "“", "'"))
        ):
            if ":" in body:
                name, message = (p.strip() for p in body.split(":", 1))
            else:
                direct_parts = body.split(None, 1)
                if len(direct_parts) != 2:
                    raise RejectedCommand(_USAGE)
                name, message = direct_parts
        else:
            raise RejectedCommand(_USAGE)
    name = name.strip().rstrip(".!?")
    if (
        not message.strip()
        or len(message) > 512
        or len(name) > 80
        or not re.fullmatch(r"[\w .'’\-]+", name)
        or not any(len(word) >= 2 for word in _words(name))
        or re.search(r"\b(?:and|or|then|everyone|them|him|her|somebody)\b", name, re.I)
    ):
        raise RejectedCommand(_USAGE)
    return WhatsAppMessage(name, message, app.lower().endswith(" web"))


def contact_index(query: str, names: list[str]) -> int:
    """Match ordered word prefixes, never substrings, spelling guesses or first hit."""
    wanted = _words(query)
    matches = []
    for index, name in enumerate(names):
        words = iter(_words(name))
        if wanted and all(
            any(word.startswith(part) for word in words) for part in wanted
        ):
            matches.append(index)
    if len(matches) != 1:
        raise DesktopError(_NARROW if matches else _MISSING)
    return matches[0]


def _walk(root, depth=12, limit=400):
    """Bound UIA scans. Do not descend into existing chat or message lists."""
    queue = deque([(root, 0)])
    while queue:
        if limit <= 0:
            raise DesktopError("Too many results. Use a more specific contact name.")
        limit -= 1
        node, level = queue.popleft()
        yield node
        if level and node.AutomationId in {"main", "pane-side"}:
            continue
        if level < depth and node.ControlTypeName not in (
            "DataGridControl",
            "ListControl",
            "TableControl",
            "DataItemControl",
        ):
            queue.extend((child, level + 1) for child in node.GetChildren())


def _site(document):
    value = document.GetValuePattern()
    if not value:
        return False
    url = urlsplit(value.Value)
    return url.scheme == "https" and url.netloc.lower() == "web.whatsapp.com"


def _one(nodes):
    candidates = list(nodes)
    return candidates[0] if len(candidates) == 1 else None


class WhatsAppSender:
    """Bind every operation to one foreground WhatsApp document and contact."""

    def __init__(self, desktop):
        self.desktop = desktop
        self.auto = desktop.auto

    def _existing_window(self, processes):
        get_root = getattr(self.auto, "GetRootControl", None)
        get_procs = getattr(self.auto, "GetProcesses", None)
        if not callable(get_root) or not callable(get_procs):
            return None
        pids = {
            p.pid
            for p in get_procs(False)
            if getattr(p, "exeName", "").lower() in processes
        }
        if not pids:
            return None
        root = get_root()
        if root is None:
            return None
        for win in root.GetChildren():
            hwnd = getattr(win, "NativeWindowHandle", 0)
            if not hwnd or getattr(win, "ProcessId", None) not in pids:
                continue
            if not getattr(win, "IsOffscreen", False):
                for node in _walk(win, depth=18):
                    if (
                        node.ControlTypeName == "DocumentControl"
                        and _site(node)
                        and not node.IsOffscreen
                    ):
                        return win
            elif "whatsapp" in (getattr(win, "Name", "") or "").lower():
                return win
        return None

    def _focus_window(self, window) -> None:
        hwnd = getattr(window, "NativeWindowHandle", 0)
        if hwnd and sys.platform == "win32":
            user32 = ctypes.windll.user32
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)
            user32.SetForegroundWindow(hwnd)
            return
        focus = getattr(window, "SetFocus", None)
        if callable(focus):
            focus()

    def _open(self, web):
        desktop = self.desktop
        desktop.check()
        try:
            plan = DesktopAppResolver().resolve_launch_plan(
                "whatsapp web" if web else "whatsapp"
            )
        except AppLaunchError as exc:
            raise DesktopError("Install WhatsApp or a supported browser.") from exc

        processes = (
            {plan.executable.replace("\\", "/").rsplit("/", 1)[-1].lower()}
            if plan.kind == "browser_url"
            else {
                "whatsapp.root.exe",
                "whatsapp.exe",
                "whatsappdesktop.exe",
                "applicationframehost.exe",
            }
        )

        existing = self._existing_window(processes)
        if existing is not None:
            self._focus_window(existing)
        else:
            try:
                execute_launch_resolution(plan)
            except AppLaunchError as exc:
                raise DesktopError("Install WhatsApp or a supported browser.") from exc

        def opened():
            window = self.auto.GetForegroundControl()
            if not window or not window.NativeWindowHandle:
                return None
            pid = window.ProcessId
            if not any(
                p.pid == pid and p.exeName.lower() in processes
                for p in self.auto.GetProcesses(False)
            ):
                return None
            for node in _walk(window, depth=18):
                if (
                    node.ControlTypeName == "DocumentControl"
                    and _site(node)
                    and not node.IsOffscreen
                ):
                    desktop.hwnd = window.NativeWindowHandle
                    return node
            return None

        self.document = desktop.wait(opened, "Open WhatsApp, sign in and retry.", 15)
        self._check()

    def _check(self):
        self.desktop.check()
        if self.document.IsOffscreen or not _site(self.document):
            raise DesktopError("WhatsApp changed. Stopped.")

    def _picker(self):
        def search():
            self._check()
            return next(
                (
                    c
                    for c in _walk(self.document, depth=20)
                    if c.ControlTypeName == "EditControl"
                    and c.Name.startswith("Search name")
                    and not c.IsOffscreen
                ),
                None,
            )

        def new_chat():
            self._check()
            return next(
                (
                    c
                    for c in _walk(self.document)
                    if c.ControlTypeName == "ButtonControl"
                    and c.Name == "New chat"
                    and c.IsEnabled
                    and not c.IsOffscreen
                ),
                None,
            )

        edit = search()
        if not edit:
            button = self.desktop.wait(
                new_chat, "Sign in and open Chats in WhatsApp.", 15
            )
            self._check()
            button.GetInvokePattern().Invoke()
            edit = self.desktop.wait(
                search, "Couldn’t open the WhatsApp contact search."
            )
        # Scope results to the smallest panel containing the New chat heading.
        panel = edit
        for _ in range(6):
            panel = panel.GetParentControl()
            if any(
                c.ControlTypeName == "TextControl" and c.Name == "New chat"
                for c in _walk(panel, depth=3)
            ):
                return panel, edit
        raise DesktopError("Couldn’t verify the WhatsApp contact picker.")

    def _select(self, name, *, open_chat=True):
        panel, edit = self._picker()
        value = edit.GetValuePattern()
        if not value or value.Value:
            raise DesktopError("Clear the WhatsApp search and try again.")
        query = max(_words(name), key=len)
        self._check()
        value.SetValue(query)
        self.desktop.cancel.wait(0.6)
        previous = None

        def settled():
            nonlocal previous
            self._check()
            if value.Value != query:
                raise DesktopError("WhatsApp search changed. Stopped.")
            rows = [c for c in _walk(panel) if c.ControlTypeName == "DataItemControl"]
            names = [r.Name for r in rows]
            if names and names == previous:
                return rows, names
            previous = names
            return None

        try:
            rows, names = self.desktop.wait(settled, _MISSING)
            # Refine a long, virtualized result list before deciding uniqueness.
            if any(row.IsOffscreen for row in rows) and len(_words(name)) > 1:
                query = name
                previous = None
                self._check()
                value.SetValue(query)
                self.desktop.cancel.wait(0.6)
                rows, names = self.desktop.wait(settled, _MISSING)
            if any(row.IsOffscreen for row in rows):
                raise DesktopError(_NARROW)
            index = contact_index(name, names)
            selected = names[index]
            if not open_chat:
                # Chat management must not open an unread conversation.
                back = _one(
                    c for c in _walk(panel, depth=4)
                    if c.ControlTypeName == "ButtonControl" and c.Name == "Back"
                    and c.IsEnabled and not c.IsOffscreen
                )
                if not back:
                    raise DesktopError("Couldn’t close the contact picker.")
                self._check()
                back.GetInvokePattern().Invoke()
                self.desktop.cancel.wait(0.35)
                return selected

            def visible_row():
                current = settled()
                if not current:
                    return None
                if current[1] != names:
                    raise DesktopError("WhatsApp results changed. Try again.")
                row = current[0][index]
                box = row.BoundingRectangle
                x, y = (box.left + box.right) // 2, (box.top + box.bottom) // 2
                hit = self.auto.ControlFromPoint(x, y)
                for _ in range(5):
                    if not hit:
                        break
                    if self.auto.ControlsAreSame(hit, row) and row.Name == selected:
                        return x, y
                    hit = hit.GetParentControl()
                return None

            point = self.desktop.wait(
                visible_row, "WhatsApp contact moved or is covered."
            )
        except DesktopError:
            # Leave the picker ready for a more specific request.
            self._check()
            if value.Value == query:
                value.SetValue("")
            raise
        self.desktop.check()
        self.auto.Click(*point, waitTime=0.3)
        return selected

    def _chat(self, name):
        self._check()
        main = next((c for c in _walk(self.document) if c.AutomationId == "main"), None)
        if not main:
            return None
        regions = list(_walk(main, depth=3))
        header = _one(c for c in regions if c.LocalizedControlType == "header")
        footer = _one(c for c in regions if c.LocalizedControlType == "footer")
        if not header or not footer:
            return None
        if not any(
            c.ControlTypeName == "TextControl" and c.Name == name for c in _walk(header)
        ):
            return None
        edit = _one(
            c
            for c in _walk(footer)
            if c.ControlTypeName == "EditControl"
            and c.Name == f"Type a message to {name}"
            and c.IsEnabled
            and not c.IsOffscreen
        )
        if edit:
            return edit, footer
        return None

    def send(self, request: WhatsAppMessage) -> str:
        self._open(request.web)
        name = self._select(request.recipient)
        edit, _ = self.desktop.wait(
            lambda: self._chat(name), "Couldn’t verify the selected WhatsApp chat."
        )
        value = edit.GetValuePattern()
        if not value or value.IsReadOnly or value.Value.strip("\r\n"):
            raise DesktopError("Clear the existing WhatsApp draft before sending.")
        self._check()
        if not edit.HasKeyboardFocus:
            edit.SetFocus()
        self.desktop.wait(
            lambda: edit.HasKeyboardFocus, "Couldn’t focus the WhatsApp message box."
        )
        # WebView2 may discard ValuePattern.SetValue for contenteditable drafts.
        # Use literal Unicode, never shortcut syntax or the shared clipboard.
        chat = self._chat(name)
        if (
            not chat
            or not self.auto.ControlsAreSame(chat[0], edit)
            or value.Value.strip("\r\n")
            or not edit.HasKeyboardFocus
        ):
            raise DesktopError("WhatsApp chat or draft changed. Stopped.")
        self.desktop.check()
        if not request.text.isprintable() or not _win32_send_unicode_text(request.text):
            raise DesktopError("Check the WhatsApp draft before retrying.")

        def ready():
            chat = self._chat(name)
            if not chat or not self.auto.ControlsAreSame(chat[0], edit):
                raise DesktopError("Chat changed. Check WhatsApp before retrying.")
            return _one(
                c
                for c in _walk(chat[1])
                if c.ControlTypeName == "ButtonControl"
                and c.Name == "Send"
                and c.IsEnabled
                and not c.IsOffscreen
            )

        button = self.desktop.wait(
            ready, "Couldn’t verify Send. Check the WhatsApp draft."
        )
        self._check()
        if not edit.HasKeyboardFocus or value.Value.rstrip("\r\n") != request.text:
            raise DesktopError("Draft changed. Check WhatsApp before retrying.")
        # One targeted action only. Never press Enter or retry an uncertain send.
        self.desktop.check()
        uncertain = "Send unconfirmed. Check WhatsApp before retrying."
        try:
            button.GetInvokePattern().Invoke()

            def cleared():
                chat = self._chat(name)
                return chat and not chat[0].GetValuePattern().Value.strip("\r\n")

            self.desktop.wait(cleared, uncertain)
        except Exception as exc:
            raise DesktopError(uncertain) from exc
        return "Message submitted to WhatsApp"
