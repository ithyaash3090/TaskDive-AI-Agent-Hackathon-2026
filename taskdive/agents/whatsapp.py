"""Direct, single-recipient WhatsApp sends from the Windows Spotlight command bar."""

from __future__ import annotations

import ctypes
import re
import sys
import time
import unicodedata
from collections import deque
from dataclasses import dataclass
from urllib.parse import urlsplit

from taskdive.agents.app_controls import _refreshable
from taskdive.agents.app_launcher import (
    AppLaunchError,
    DesktopAppResolver,
    execute_launch_resolution,
)
from taskdive.agents.desktop_language import DesktopError, RejectedCommand
from taskdive.agents.executor import _focus_win32_window, _win32_send_unicode_text
from taskdive.agents.note_files import choose_file, matches_note

_APP = r"(?:whats\s?app?(?: web)?|wapp|wp|wa)"
_PREFIX = re.compile(
    rf"^(?:(?:yo|hey|hi|bro|bruh|dude|fam|please|pls+|plz|(?:can|could) (?:you|u) (?:please )?)[:, ]+)*"
    rf"(?:(?:open|launch|start|go to|switch to|bring up|pull up|hop on|fire up) (?P<app>{_APP})(?:,? (?:and then|and|then) |, ))?"
    r"(?P<verb>send|dm|msg|message|txt|text|ping) +(?P<body>.+)$",
    re.I,
)
_SUFFIX = re.compile(
    rf" (?:in|on|via|using|through|thru|over|by) (?:the )?({_APP})(?: (?:app|desktop))?[.!?]?$",
    re.I,
)
_USAGE = "Try “Send hi to Alex Smith on WhatsApp”. Quote a message containing “to”."
_NARROW = "Several contacts may match. Add a surname or initials and try again."
_MISSING = "No matching WhatsApp contact. Check the saved name and try again."


@dataclass(frozen=True, repr=False)
class WhatsAppMessage:
    recipient: str
    text: str
    web: bool = False
    group: bool = False


def _words(name: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", name).casefold()
    return re.findall(r"[^\W_]+", normalized)


def scheduled_whatsapp(command: str) -> str:
    """Never infer a message from the second word of a scheduled contact name."""
    match = _PREFIX.fullmatch(command)
    if not match:
        return command
    body = match["body"]
    suffix = _SUFFIX.search(body)
    app = match["app"] or (suffix and suffix[1])
    if not app or match["verb"].lower() == "send":
        return command
    if suffix and not match["app"]:
        body = body[:suffix.start()]
    if body.startswith(('"', "“", "'")):
        return command
    direct = re.fullmatch(r'(.+?)(?: *: *| +saying +| +(?="))(.*)', body, re.I)
    if direct:
        name, message = direct.groups()
        if not message.strip():
            raise RejectedCommand("Add a WhatsApp message after the contact name.")
        if message.startswith('"') and message.endswith('"'):
            message = message[1:-1]
        if not message.strip() or '"' in message:
            raise RejectedCommand(_USAGE)
        return f'Open {app} and send "{message}" to {name}'
    if re.search(r" +in +\d+ +(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)$", body, re.I):
        raise RejectedCommand("Use ‘text Full Name: message’ and specify the time once.")
    if re.search(r" +(?:to|in (?:the )?group) +", body, re.I):
        return command
    if re.search(r" +in +", body, re.I):
        raise RejectedCommand("Use ‘text message in group Group Name’ or choose review.")
    return f"Open {app} and open chat with {body}"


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
    inline = re.fullmatch(
        rf"(.+?) +(?:to|in) +(?:the )?({_APP}) +group +(.+)", body, re.I
    )
    if not app and inline:
        app = inline[2]
        body = f"{inline[1]} to group {inline[3]}"
    verb = match["verb"].lower()
    if not app:
        if (
            "@" in cleaned
            or re.search(
                r"\b(?:mail|gmail|outlook|email|letter|file|folder|slack|discord|telegram|teams)\b",
                cleaned,
                re.I,
            )
            or (verb == "send" and not re.search(r" +to +", body, re.I))
        ):
            return None
        app = "whatsapp"
    if len(command) > 800 or not command.isprintable():
        raise RejectedCommand(_USAGE)
    if suffix:
        body = body[: suffix.start()]
    quoted = re.fullmatch(
        r'(?:"([^"]+)"|“([^”]+)”|\'([^\']+)\') +(to|in) +(.+)', body, re.I
    )
    if quoted:
        message = quoted[1] or quoted[2] or quoted[3]
        separator, name = quoted[4], quoted[5]
    else:
        has_to = bool(re.search(r" +to +", body, re.I))
        has_in = bool(re.search(r" +in +", body, re.I))
        separator = "to" if has_to else "in"
        parts = re.split(rf" +{separator} +", body, flags=re.I)
        if (has_to or has_in) and len(parts) == 2 and not body.startswith(('"', "“", "'")):
            message, name = parts
            if re.search(r"\b(?:and then|then send|and send)\b", message, re.I):
                raise RejectedCommand(_USAGE)
        elif (
            verb in {"dm", "msg", "message", "txt", "text", "ping"}
            and not body.startswith(('"', "“", "'"))
        ):
            separator = "to"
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
    if re.fullmatch(r"(?:the +)?group(?: +chat)?(?: +called)?", name, re.I):
        raise RejectedCommand("Name one WhatsApp group.")
    group_name = re.fullmatch(
        r"(?:the +)?(?:group(?: +chat)?(?: +called)? +(.+)|(.+?) +group(?: +chat)?)",
        name,
        re.I,
    )
    group = separator.casefold() == "in" or bool(group_name)
    if group_name:
        name = (group_name[1] or group_name[2]).strip()
    if (
        not message.strip()
        or len(message) > 512
        or len(name) > 80
        or not re.fullmatch(r"[\w .'’\-]+", name)
        or not any(len(word) >= 2 for word in _words(name))
        or re.search(r"\b(?:and|or|then|everyone|them|him|her|somebody)\b", name, re.I)
    ):
        raise RejectedCommand(_USAGE)
    return WhatsAppMessage(name, message, app.lower().endswith(" web"), group)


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


def _walk(root, depth=12, limit=2500, *, error_on_limit=False):
    """Bound UIA scans. Do not descend into existing chat, message, or foreign document trees."""
    queue = deque([(root, 0)])
    while queue:
        if limit <= 0:
            if error_on_limit:
                raise DesktopError(
                    "Too many results. Use a more specific contact name."
                )
            return
        limit -= 1
        node, level = queue.popleft()
        yield node
        if level and node.AutomationId in {"main", "pane-side"}:
            continue
        if (
            level
            and node.ControlTypeName == "DocumentControl"
            and not _site(node)
        ):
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


def _visible(node):
    return node.IsEnabled and not node.IsOffscreen


def _control(root, names, kind="ButtonControl"):
    return _one(
        c
        for c in _walk(root, 18)
        if c.ControlTypeName == kind and c.Name in names and _visible(c)
    )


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
            if not user32.SetForegroundWindow(hwnd):
                _focus_win32_window(hwnd)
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
        self._host_hwnd = desktop.hwnd if plan.kind != "browser_url" else None
        self._check()

    def _check(self):
        # WhatsApp Desktop can hand focus to a separate WebView2 HWND. Never
        # accept another window based on its class name or URL alone.
        host = getattr(self, "_host_hwnd", None)
        if host and hasattr(self.auto, "GetForegroundWindow"):
            hwnd = self.auto.GetForegroundWindow()
            if hwnd and hwnd != self.desktop.hwnd:
                window = self.auto.GetForegroundControl()
                if (
                    window
                    and window.NativeWindowHandle == hwnd
                    and (
                        hwnd == host
                        or window.ClassName
                        in {"Chrome_RenderWidgetHostHWND", "Chrome_WidgetWin_1"}
                    )
                    and any(
                        c.ControlTypeName == "DocumentControl"
                        and not c.IsOffscreen
                        and self.auto.ControlsAreSame(c, self.document)
                        for c in _walk(window, 18)
                    )
                ):
                    self.desktop.hwnd = hwnd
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
            rows = [
                c
                for c in _walk(panel, limit=1200, error_on_limit=True)
                if c.ControlTypeName == "DataItemControl"
            ]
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
                    c
                    for c in _walk(panel, depth=4)
                    if c.ControlTypeName == "ButtonControl"
                    and c.Name == "Back"
                    and c.IsEnabled
                    and not c.IsOffscreen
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

    @_refreshable
    def _chat(self, name, *, group: bool | None = False):
        """Require a matching header and composer. None allows either chat type."""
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
        labels = set()
        if group is not True:
            labels.add(f"Type a message to {name}")
        if group is not False:
            labels.add(f"Type a message to group {name}")
        edit = _one(
            c
            for c in _walk(footer)
            if c.ControlTypeName == "EditControl"
            and c.Name in labels
            and c.IsEnabled
            and not c.IsOffscreen
        )
        if edit:
            return edit, footer
        return None

    def _click(self, node, *, right=False, inside=None):
        """WebView2 descendants can have their own window handle. Verify the hit by ancestry."""

        def point():
            self._check()
            if not _visible(node):
                return None
            box = node.BoundingRectangle
            x, y = (box.left + box.right) // 2, (box.top + box.bottom) // 2
            hit = self.auto.ControlFromPoint(x, y)
            for _ in range(12):
                if not hit:
                    break
                if self.auto.ControlsAreSame(
                    hit, inside if inside is not None else node
                ):
                    return x, y
                hit = hit.GetParentControl()
            return None

        position = self.desktop.wait(point, "WhatsApp control is hidden or covered.", 2)
        self.desktop.check()
        click = self.auto.RightClick if right else self.auto.Click
        click(*position, waitTime=0.3)

    def _invoke(self, node):
        self._check()
        if not node or not _visible(node):
            raise DesktopError("WhatsApp doesn’t offer this action here.")
        pattern = node.GetPattern(self.auto.PatternId.InvokePattern)
        if pattern:
            self._check()
            pattern.Invoke()
        else:
            self._click(node)

    def _tab(self, label):
        labels = {label}
        if label == "Favourites":
            labels.add("Favorites")
        if label == "Unread":
            labels.add("Unread chats")

        def find():
            self._check()
            return _control(self.document, labels)

        button = self.desktop.wait(
            find, "Open Chats in WhatsApp and check the requested tab.", 6
        )
        toggle = button.GetPattern(self.auto.PatternId.TogglePattern)
        if toggle:
            if toggle.ToggleState != 1:
                self._check()
                toggle.Toggle()
                self.desktop.wait(
                    lambda: toggle.ToggleState == 1, "WhatsApp didn’t switch tabs."
                )
        else:
            self._invoke(button)
        return f"WhatsApp · {label}"

    def _chat_rows(self):
        """Only chat titles, excluding results from message bodies and contacts."""
        self._check()
        side = next(
            (c for c in _walk(self.document, 18) if c.AutomationId == "pane-side"), None
        )
        if not side:
            return []
        grid = _one(c for c in _walk(side) if c.ControlTypeName == "DataGridControl")
        if not grid:
            return []
        matches = []
        chats = grid.Name == "Chat list"
        for row in grid.GetChildren():
            if row.LocalizedControlType != "row":
                continue
            heading = next(
                (c for c in row.GetChildren() if c.LocalizedControlType == "heading"),
                None,
            )
            if heading:
                chats = heading.Name in {"Chats", "Groups", "Group chats"}
                continue
            if not chats:
                continue
            # Search highlights split the name into multiple text nodes.
            # Exclude the timestamp, preview and all rows in the Messages section.
            cell = next(
                (
                    c
                    for c, i in self.auto.WalkControl(row, maxDepth=5)
                    if i > 1 and c.ControlTypeName == "DataItemControl"
                ),
                None,
            )
            if not cell:
                continue
            # Group rows can have an accessibility label before the title.
            label = next(
                (c for c in cell.GetChildren() if c.ControlTypeName == "GroupControl"),
                None,
            )
            if not label:
                continue
            title = "".join(
                c.Name for c in _walk(label) if c.ControlTypeName == "TextControl"
            )
            if title.strip():
                matches.append((title, row))
        return matches

    def _chat_row(self, name):
        return _one(
            row for title, row in self._chat_rows() if title == name and _visible(row)
        )

    def _show_search(self, groups):
        self._check()
        prefix = "Search group" if groups else "Search or start"

        def find_box(nodes):
            return _one(
                c
                for c in nodes
                if c.ControlTypeName == "EditControl"
                and _visible(c)
                and c.Name.startswith(prefix)
            )

        nodes = list(_walk(self.document, 18))
        if any(
            c.ControlTypeName == "TextControl"
            and c.Name == "New chat"
            and not c.IsOffscreen
            for c in nodes
        ):
            self._invoke(_control(self.document, {"Back"}))
            self.desktop.wait(
                lambda: _control(self.document, {"All"}), "Open Chats in WhatsApp."
            )
        else:
            box = find_box(nodes)
            if box:
                return box
            if (
                not groups
                and not _control(self.document, {"Chats"})
                and _control(self.document, {"New chat"})
            ):
                return None
        self._tab("Chats")

        def search():
            self._check()
            return find_box(_walk(self.document, 18))

        box = search()
        if box:
            return box
        if groups:
            button = _control(self.document, {"Groups"})
            if not button:
                more = _control(self.document, {"More lists"})
                expand = more and more.GetPattern(
                    self.auto.PatternId.ExpandCollapsePattern
                )
                if expand and expand.ExpandCollapseState == 0:
                    self._check()
                    expand.Expand()
                button = self.desktop.wait(
                    lambda: _control(self.document, {"Groups"}, "CheckBoxControl"),
                    "Open Groups in WhatsApp.",
                )
            self._check()
            toggle = button.GetPattern(self.auto.PatternId.TogglePattern)
            if not toggle:
                self._invoke(button)
            elif toggle.ToggleState == 0:
                toggle.Toggle()
        else:
            self._tab("All")
        return self.desktop.wait(search, "Open Chats and clear WhatsApp search.")

    def _activate_row(self, row, verify):
        """Click the title area. Focusing a WebView2 grid cell only highlights it."""
        box = row.BoundingRectangle
        if box.right <= box.left or box.bottom <= box.top:
            raise DesktopError("The matching WhatsApp chat is hidden.")
        x = box.left + (box.right - box.left) * 45 // 100
        y = box.top + (box.bottom - box.top) // 3
        self._check()
        hit = self.auto.ControlFromPoint(x, y)
        # A native WebView2 hit may stop at the container, or the document
        # itself. Allow only a real ancestor of this row in the same document.
        ancestors = []
        parent = row
        for _ in range(24):
            if not parent:
                break
            ancestors.append(parent)
            if self.auto.ControlsAreSame(parent, self.document):
                break
            parent = parent.GetParentControl()
        if not self.auto.ControlsAreSame(ancestors[-1], self.document):
            raise DesktopError("WhatsApp chat list changed. Stopped.")
        for depth in range(16):
            if not hit:
                break
            if self.auto.ControlsAreSame(hit, row):
                break
            if (
                depth == 0
                and self._host_hwnd
                and hit.ControlTypeName
                in {"GroupControl", "DocumentControl", "DataGridControl"}
                and any(self.auto.ControlsAreSame(hit, p) for p in ancestors[1:])
            ):
                break
            if hit.ControlTypeName not in {
                "GroupControl",
                "TextControl",
                "DataItemControl",
                "ImageControl",
            }:
                raise DesktopError("Another control covers the WhatsApp chat.")
            if hit.LocalizedControlType == "row":
                raise DesktopError("Another row covers the WhatsApp chat.")
            hit = hit.GetParentControl()
        else:
            hit = None
        verify()
        if not hit or not _visible(row) or row.BoundingRectangle != box:
            raise DesktopError("WhatsApp chat moved or is covered.")
        self._check()
        self.auto.Click(x, y, waitTime=0.15)

    def _message_chat(self, request, title):
        # A full chat title can identify a group with no explicit "group" word.
        # A shortened first name must never authorize a group message.
        if request.group:
            group = True
        elif _words(title) == _words(request.recipient):
            group = None
        else:
            group = False
        return self._chat(title, group=group)

    def _message_target(self, request):
        box = self._show_search(request.group)
        if not box:
            if request.group:
                raise DesktopError("Open Groups in WhatsApp.")
            return self._select(request.recipient)
        value = box.GetValuePattern()
        if not value or value.Value:
            raise DesktopError("Clear WhatsApp search before sending.")
        query = request.recipient
        wanted = _words(query)
        previous = None

        @_refreshable
        def settled():
            nonlocal previous
            self._check()
            if value.Value != query:
                raise DesktopError("WhatsApp search changed. Stopped.")
            chats = self._chat_rows()
            rows = [(title, row) for title, row in chats if _words(title) == wanted]
            if not rows and not request.group:
                # Whole leading words only. A longer first name sharing a
                # spelling prefix is not the same person's first name.
                rows = [
                    (title, row)
                    for title, row in chats
                    if _words(title)[: len(wanted)] == wanted
                ]
            if len(rows) > 1:
                raise DesktopError("Multiple WhatsApp chats match. Use a unique name.")
            if not rows:
                previous = None
                return None
            title, row = rows[0]
            if not _visible(row):
                raise DesktopError("The matching WhatsApp chat is unavailable.")
            if (
                previous
                and title == previous[0]
                and self.auto.ControlsAreSame(row, previous[1])
            ):
                return title, row
            previous = title, row
            return None

        self._check()
        value.SetValue(query)
        try:
            self.desktop.cancel.wait(0.35)
            deadline = time.monotonic() + (4 if request.group else 1.6)
            while time.monotonic() < deadline:
                match = settled()
                if match:
                    break
                self.desktop.cancel.wait(0.12)
            else:
                match = None
            if match:
                title, row = match

                def verify():
                    if not settled():
                        raise DesktopError("WhatsApp chat changed. Stopped.")
                    self._check()

                self._activate_row(row, verify)
                # Do not clear search until the right conversation has opened.
                self.desktop.wait(
                    lambda: self._message_chat(request, title),
                    "The selected WhatsApp chat didn’t open or the recipient didn’t match.",
                )
                return title
        finally:
            self._clear_query(value, query)
        if request.group:
            raise DesktopError("No matching WhatsApp group. Check the full title.")
        # Preserve contact prefix matching when no existing chat has that title.
        return self._select(query)

    @_refreshable
    def _clear_query(self, value, query):
        # Navigating into the chat can replace the search field.
        self._check()
        if value.Value == query:
            value.SetValue("")

    def _prepare_message(self, request: WhatsAppMessage):
        self._open(request.web)
        name = self._message_target(request)
        edit, _ = self.desktop.wait(
            lambda: self._message_chat(request, name),
            "Couldn’t verify the selected WhatsApp chat.",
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
        chat = self._message_chat(request, name)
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
            chat = self._message_chat(request, name)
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
        return name, button

    def _attachment_nodes(self):
        self._check()
        nodes = list(_walk(self.document, 18))
        main = _one(n for n in nodes if n.AutomationId == "main")
        if main:
            nodes.extend(n for n in _walk(main) if n is not main)
        return [n for n in nodes if _visible(n)]

    @_refreshable
    def _file_preview(self, name, filename):
        nodes = self._attachment_nodes()
        main = _one(n for n in nodes if n.AutomationId == "main")
        if not main:
            return None
        header = _one(
            n for n in _walk(main, depth=3) if n.LocalizedControlType == "header"
        )
        if not header or not any(
            c.ControlTypeName == "TextControl" and c.Name == name and _visible(c)
            for c in _walk(header)
        ):
            return None
        if not any(n.Name == filename for n in nodes):
            return None
        buttons = []
        for node in nodes:
            if node.ControlTypeName == "ButtonControl":
                # WhatsApp Desktop includes the attachment count in the
                # accessible name, even though the button shows only an arrow.
                if node.Name in {"Send", "Send 1 selected"}:
                    buttons.append(node)
                elif re.fullmatch(r"Send \d+ selected", node.Name, re.I):
                    raise DesktopError(
                        "Expected one WhatsApp attachment. Nothing sent."
                    )
            if node.ControlTypeName == "EditControl" and (
                "caption" in node.Name.lower() or node.Name.startswith("Type a message")
            ):
                value = node.GetValuePattern()
                if not value or value.Value.strip():
                    raise DesktopError("Attachment caption changed. Nothing sent.")
            if re.fullmatch(
                r"(?:[2-9]|\d{2,}) (?:files|documents|attachments)(?: selected)?",
                node.Name,
                re.I,
            ):
                raise DesktopError("Multiple attachments detected. Nothing sent.")
        return _one(buttons)

    def send_note(self, recipient, web, path, text):
        """Only attach the output of this run to one exact personal chat."""
        request = WhatsAppMessage(recipient, "", web)
        self._open(web)
        name = self._message_target(request)
        if _words(name) != _words(recipient):
            raise DesktopError("Use the full WhatsApp contact name. Nothing sent.")
        edit, footer = self.desktop.wait(
            lambda: self._chat(name), "Couldn’t verify a personal WhatsApp chat."
        )
        value = edit.GetValuePattern()
        if not value or value.IsReadOnly or value.Value.strip("\r\n"):
            raise DesktopError(
                "Clear the existing WhatsApp draft before attaching a file."
            )
        self._invoke(_control(footer, {"Attach", "Attach file", "Attach files"}))

        def document_option():
            nodes = self._attachment_nodes()
            for kind in ("MenuItemControl", "ButtonControl", "TextControl"):
                option = _one(
                    n
                    for n in nodes
                    if n.ControlTypeName == kind and n.Name == "Document"
                )
                if option:
                    return option
            return None

        option = self.desktop.wait(
            document_option, "Couldn’t find WhatsApp’s Document option."
        )
        if (
            not matches_note(path, text)
            or not self._chat(name)
            or value.Value.strip("\r\n")
        ):
            raise DesktopError("The saved file or chat changed. Nothing sent.")
        self._invoke(option)
        choose_file(self.desktop, path)
        button = self.desktop.wait(
            lambda: self._file_preview(name, path.name),
            "Check the WhatsApp attachment preview. Nothing sent.",
            12,
        )
        current = self._file_preview(name, path.name)
        if (
            not current
            or not self.auto.ControlsAreSame(button, current)
            or not matches_note(path, text)
        ):
            raise DesktopError("Attachment or chat changed. Nothing sent.")
        self._check()
        uncertain = "File submission unconfirmed. Check WhatsApp before retrying."

        def preview_closed():
            # The filename can stay visible in the outgoing chat bubble.
            # Wait for the preview controls to disappear, not the filename.
            if not self._chat(name):
                return False
            return not any(
                (
                    n.ControlTypeName == "ButtonControl"
                    and (
                        n.Name in {"Add file", "Send"}
                        or re.fullmatch(r"Send \d+ selected", n.Name)
                    )
                )
                or (n.ControlTypeName == "EditControl" and "caption" in n.Name.lower())
                for n in self._attachment_nodes()
            )

        try:
            button.GetInvokePattern().Invoke()
            self.desktop.wait(preview_closed, uncertain, 12)
        except Exception as exc:
            raise DesktopError(uncertain) from exc
        return f"Submitted Documents/TaskDive/{path.name} to WhatsApp"

    def send(self, request: WhatsAppMessage) -> str:
        name, button = self._prepare_message(request)
        # One targeted action only. Never press Enter or retry an uncertain send.
        self._check()
        uncertain = "Send unconfirmed. Check WhatsApp before retrying."
        try:
            button.GetInvokePattern().Invoke()

            def cleared():
                chat = self._message_chat(request, name)
                return chat and not chat[0].GetValuePattern().Value.strip("\r\n")

            self.desktop.wait(cleared, uncertain)
        except Exception as exc:
            raise DesktopError(uncertain) from exc
        return "Message submitted to WhatsApp"
