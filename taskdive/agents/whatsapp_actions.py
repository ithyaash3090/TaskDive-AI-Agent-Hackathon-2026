"""Local WhatsApp commands. No generated plan can issue these actions."""

from __future__ import annotations

import re
from dataclasses import dataclass

from taskdive.agents.desktop_language import (
    DesktopError,
    NON_REQUEST,
    POLITE,
    RejectedCommand,
)
from taskdive.agents.whatsapp import (
    WhatsAppSender,
    _APP,
    _SUFFIX,
    _one,
    _walk,
    _words,
    contact_index,
)


@dataclass(frozen=True, repr=False)
class WhatsAppAction:
    action: str
    contact: str = ""
    web: bool = False


_TABS = {
    "status": "Status",
    "statuses": "Status",
    "status updates": "Status",
    "calls": "Calls",
    "call history": "Calls",
    "chats": "Chats",
    "archived": "Archived",
    "archived chats": "Archived",
    "channels": "Channels",
    "communities": "Communities",
    "settings": "Settings",
    "unread": "Unread",
    "unread chats": "Unread",
    "favorites": "Favourites",
    "favourites": "Favourites",
    "groups": "Groups",
    "all chats": "All",
}
_CHAT = {
    "archive": "Archive chat",
    "unarchive": "Unarchive chat",
    "pin": "Pin chat",
    "unpin": "Unpin chat",
    "mark_read": "Mark as read",
    "mark_unread": "Mark as unread",
}
_CALLS = {"voice": "Voice call", "video": "Video call"}
_END_CALL_LABELS = (
    "End call",
    "Leave call",
    "Hang up",
    "Cancel call",
    "Disconnect",
    "Leave",
    "End",
)
_DECLINE_CALL_LABELS = ("Decline", "Reject", "Ignore", "Dismiss")
_BARE_END_CALL = re.compile(
    r"^(?:cut|end|stop|hang ?up|disconnect|cancel|quit|drop)(?: (?:the|this|my|current|ongoing))? call$|^hang ?up$",
    re.I,
)
_BARE_DECLINE_CALL = re.compile(
    r"^(?:decline|reject|ignore)(?: (?:the|this|incoming))? call$",
    re.I,
)
_DELETE = {"delete_everyone": "Delete for everyone", "delete_me": "Delete for me"}
_SCOPE = r"(?P<scope>everyone|me|myself)"
_LAST = (
    r"(?:delete|remove|unsend|recall) (?:the |my )?(?:last|latest|most recent) "
    r"(?:sent |outgoing )?(?:text(?: message)?|message) "
    r"(?:(?:that )?i (?:just )?)?(?:sent )?(?:to|in (?:my )?chat with) (.+)"
)


_BARE_CALL = re.compile(
    r"^(?:make |start |place )?(?:a )?(?:(voice|audio|video|phone)[ -]?)?call "
    r"(?:to |with )?(?P<name>[\w .'’\-]{1,80})(?: (?:on|by|using|via) (video|voice|audio))?$",
    re.I,
)
_BARE_CALL_STOPWORDS = re.compile(
    r"\b(?:history|log|logs|and|or|then|if|when|unless|everyone|anyone|someone|"
    r"him|her|them|myself|me|it|this|that|there|here|back|again|later|now|"
    r"all|contacts|my|our|your|please|for|to|instead|group|a|an|the)\b",
    re.I,
)


def parse_whatsapp_action(command: str) -> WhatsAppAction | None:
    """Require an explicit WhatsApp context, one intent and a named contact."""
    text = POLITE.sub("", command.strip()).strip(" .!?").replace("’", "'")
    clean_end = re.sub(r" +please$", "", text, flags=re.I).strip()
    if NON_REQUEST.search(clean_end):
        if re.search(rf"\b{_APP}\b", clean_end, re.I):
            raise RejectedCommand("Use one direct WhatsApp command.")
        return None
    if re.search(r"\b(?:can|could|should|may) i\b", command, re.I):
        if re.search(rf"\b{_APP}\b", text, re.I):
            raise RejectedCommand("Use one direct WhatsApp command.")
        return None
    if _BARE_END_CALL.fullmatch(clean_end):
        return WhatsAppAction("end_call")
    if _BARE_DECLINE_CALL.fullmatch(clean_end):
        return WhatsAppAction("decline_call")
    if not re.search(rf"\b{_APP}\b", text, re.I):
        if (
            not re.match(r"^(?:how|what|why|when|where|who)\b", clean_end, re.I)
            and (bare := _BARE_CALL.fullmatch(clean_end))
        ):
            name = bare.group("name").strip()
            if not any(len(part) >= 2 for part in _words(name)) or _BARE_CALL_STOPWORDS.search(name):
                raise RejectedCommand("Specify one saved WhatsApp contact by name.")
            if bare[1] and bare[3]:
                raise RejectedCommand("Specify either voice or video.")
            kind = (bare[1] or bare[3] or "voice").lower()
            return WhatsAppAction(
                "video" if kind == "video" else "voice", name, False
            )
        return None
    if re.match(
        r"^(?:type|write|enter|insert|jot down|open (?:the )?note ?pad)\b", text, re.I
    ):
        return None
    text = clean_end
    # "on WhatsApp for me" and "for me on WhatsApp" have the same scope.
    text = re.sub(
        rf" ((?:on|in|via|using) {_APP}) (for {_SCOPE})$", r" \2 \1", text, flags=re.I
    )
    prefix = re.fullmatch(
        rf"(?:(?:open|start|launch|go to|switch to|bring up|pull up) )?({_APP})(?:,? (?:and then|then|and) |[:,]? )(.+)",
        text,
        re.I,
    )
    suffix = _SUFFIX.search(text)
    if prefix:
        app, text = prefix.groups()
    elif suffix:
        app, text = suffix[1], text[: suffix.start()]
    elif match := re.fullmatch(
        rf"((?:open|view|show|see|check|go to) (?:.+? )?)({_APP}) (.+)", text, re.I
    ):
        app, text = match[2], match[1] + match[3]
    elif match := re.fullmatch(
        rf"(?:make (?:a )?)?(voice |video |audio )?({_APP}) (voice |video |audio )?call (?:to )?(.+)",
        text,
        re.I,
    ):
        app, text = match[2], (match[1] or match[3] or "") + "call " + match[4]
    elif match := re.fullmatch(
        rf"(cut|end|stop|hang ?up|disconnect|cancel|decline|reject|ignore) (?:(?:the|my|this|current|ongoing) )?(?:(voice|video|audio) )?({_APP}) call",
        text,
        re.I,
    ):
        app, text = match[3], f"{match[1]} call"
    else:
        return None
    web = app.casefold().endswith(" web")
    text = re.sub(r" +", " ", text).strip()
    if (
        not text
        or len(command) > 800
        or not command.isprintable()
        or NON_REQUEST.search(text)
    ):
        raise RejectedCommand("Use one direct WhatsApp command.")
    label = re.sub(
        r"^(?:open|view|show|see|check|go to)(?: me)? (?:the |my )?",
        "",
        text.casefold(),
    )
    if label in _TABS:
        return WhatsAppAction(_TABS[label], web=web)

    if re.fullmatch(
        r"(?:cut|end|stop|hang ?up|disconnect|cancel|quit|drop)(?: (?:the|this|my|current|ongoing))?(?: (?:voice|video|audio))? call|^hang ?up$",
        text,
        re.I,
    ):
        return WhatsAppAction("end_call", web=web)
    if re.fullmatch(
        r"(?:decline|reject|ignore)(?: (?:the|this|incoming))?(?: (?:voice|video|audio))? call",
        text,
        re.I,
    ):
        return WhatsAppAction("decline_call", web=web)

    def target(action, name):
        name = name.strip()
        if (
            not re.fullmatch(r"[\w .'’\-]{1,80}", name)
            or not any(len(part) >= 2 for part in _words(name))
            or re.search(
                r"\b(?:and|then|everyone|him|her|them|someone|myself|me|all|contacts|my|please|for|to|instead|group)\b",
                name,
                re.I,
            )
        ):
            raise RejectedCommand("Specify one saved WhatsApp contact by name.")
        return WhatsAppAction(action, name, web)

    if match := re.fullmatch(
        r"(?:make |start |place )?(?:a )?(?:(voice|audio|video|phone)[ -]?)?call (?:to |with )?(.+?)(?: (?:on|by|using|via) (video|voice|audio))?",
        text,
        re.I,
    ):
        if match[1] and match[3]:
            raise RejectedCommand("Specify either voice or video.")
        kind = (match[1] or match[3] or "voice").lower()
        return target("video" if kind == "video" else "voice", match[2])
    if match := re.fullmatch(
        r"(?:open|view|show|see|check)(?: me)? (?:the )?(?:status(?: updates?)? (?:of|for|from) (.+)|(.+?)(?:'s)? status(?: updates?)?)",
        text,
        re.I,
    ):
        return target("view_status", match[1] or match[2])
    if match := re.fullmatch(
        r"(?:open|show|view|go to) (?:the )?(?:chat (?:with |for )?)?(.+?)(?:'s chat| chat)?",
        text,
        re.I,
    ):
        return target("chat", match[1])
    if match := re.fullmatch(
        r"(archive|unarchive|pin|unpin) (?:the |my )?(?:chat (?:with |for )?)?(.+?)(?:'s chat| chat)?",
        text,
        re.I,
    ):
        return target(match[1].lower(), match[2])
    if match := re.fullmatch(
        r"mark (?:the )?(?:chat with )?(.+?)(?:'s chat| chat)? (?:as )?(unread|read)",
        text,
        re.I,
    ):
        return target("mark_" + match[2].lower(), match[1])
    # Scope is never downgraded if WhatsApp omits the requested menu item.
    if re.match(r"^(?:delete|remove|recall|unsend)\b", text, re.I):
        scope = re.search(rf" for {_SCOPE}$", text, re.I)
        if scope:
            text = text[: scope.start()]
        if match := re.fullmatch(_LAST, text, re.I):
            return target(
                "delete_me"
                if scope and scope[1].lower() != "everyone"
                else "delete_everyone",
                match[1],
            )
        raise RejectedCommand("Try ‘Delete my last text to Alex on WhatsApp’.")
    if re.match(
        r"^(?:call|archive|unarchive|pin|unpin|mark|video call|voice call)\b",
        text,
        re.I,
    ):
        raise RejectedCommand("Name the contact and a single WhatsApp action.")
    return None


def _visible(node):
    return node.IsEnabled and not node.IsOffscreen


def _control(root, names, kind="ButtonControl"):
    return _one(
        c
        for c in _walk(root, 18)
        if c.ControlTypeName == kind and c.Name in names and _visible(c)
    )


def _sender_text(row, auto):
    """A sender marker must own the text bubble. Quoted text and ticks alone aren't proof."""
    controls = list(auto.WalkControl(row, includeTop=False, maxDepth=10))
    marker = _one(
        c
        for c, depth in controls
        if depth <= 5 and c.ControlTypeName == "GroupControl" and c.Name == "You:"
    )
    if not marker:
        return None
    siblings = marker.GetParentControl().GetChildren()
    # Text and delivery metadata are separate children of the outgoing bubble.
    texts = [
        c
        for group in siblings
        if group.ControlTypeName == "GroupControl"
        for c in group.GetChildren()
        if c.ControlTypeName == "TextControl" and c.Name.strip()
    ]
    if not any(
        c.ControlTypeName == "ButtonControl"
        and re.search(r"\b(?:read|delivered|sent)\b", c.Name, re.I)
        for c, _ in controls
    ):
        raise DesktopError("Couldn’t verify the outgoing message. Nothing deleted.")
    if len(texts) != 1 or not _visible(texts[0]):
        raise DesktopError("The latest outgoing item isn’t one visible plain text.")
    return texts[0]


class WhatsAppController(WhatsAppSender):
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

    def _status(self, query):
        self._tab("Status")

        def entries():
            self._check()
            # Only the status viewer's lists. Never click My status or an upload button.
            lists = [
                c
                for c in _walk(self.document, 18)
                if c.ControlTypeName == "ListControl" and not c.IsOffscreen
            ]
            results = []
            for listing in lists:
                for item in listing.GetChildren():
                    if item.ControlTypeName != "ListItemControl":
                        continue
                    button = _one(
                        c
                        for c in item.GetChildren()
                        if c.ControlTypeName == "ButtonControl"
                    )
                    if not button:
                        continue
                    title = _one(
                        c
                        for c in _walk(button)
                        if c.ControlTypeName == "DataItemControl" and c.Name
                    )
                    if title:
                        results.append((title.Name, button))
            return results

        rows = self.desktop.wait(
            entries, "No accessible status updates. Check the Status tab."
        )
        if any(not _visible(b) for _, b in rows):
            raise DesktopError(
                "More updates are off screen. Open the status from the list."
            )
        idx = contact_index(query, [name for name, _ in rows])
        self._invoke(rows[idx][1])
        return "WhatsApp · Status requested"

    def _verified_main(self, name):
        if not self._chat(name):
            raise DesktopError("Couldn’t verify the selected chat. Stopped.")
        main = _one(c for c in _walk(self.document) if c.AutomationId == "main")
        if not main:
            raise DesktopError("The current chat changed. Stopped.")
        return main

    def _call(self, name, action):
        main = self._verified_main(name)
        header = _one(c for c in _walk(main, 3) if c.LocalizedControlType == "header")
        label = _CALLS[action]
        button = _control(header, {label, "Start " + label.lower()}) if header else None
        if not button:
            raise DesktopError(
                "No Voice/Video call button found in this WhatsApp chat. Install WhatsApp Desktop for voice or video calls."
            )
        self._verified_main(name)
        self._invoke(button)
        # Some releases present an in-app call dialog. Never interact with OS permissions.
        self.desktop.cancel.wait(0.45)
        if self.auto.GetForegroundWindow() == self.desktop.hwnd:
            self._check()
            dialog = self._dialog()
            if dialog:
                start = _control(dialog, {"Start call", label, "Call"})
                if not start or not any(c.Name == name for c in _walk(dialog)):
                    raise DesktopError("Check the call dialog in WhatsApp.")
                self._invoke(start)
        return f"WhatsApp · {label} requested"

    def _find_call_button(self, labels):
        wanted = {item.casefold() for item in labels}
        roots = []
        if hasattr(self, "document") and self.document is not None:
            roots.append(self.document)
        get_root = getattr(self.auto, "GetRootControl", None)
        get_procs = getattr(self.auto, "GetProcesses", None)
        wa_pids = set()
        if callable(get_procs):
            wa_names = {
                "whatsapp.root.exe",
                "whatsapp.exe",
                "whatsappdesktop.exe",
                "applicationframehost.exe",
            }
            wa_pids = {
                p.pid
                for p in get_procs(False)
                if getattr(p, "exeName", "").lower() in wa_names
            }
        if callable(get_root):
            root_ctrl = get_root()
            if root_ctrl is not None:
                for win in root_ctrl.GetChildren():
                    if not getattr(win, "NativeWindowHandle", 0) or win.IsOffscreen:
                        continue
                    title = (getattr(win, "Name", "") or "").lower()
                    if win.ProcessId in wa_pids or "whatsapp" in title:
                        roots.append((win, win.NativeWindowHandle))

        seen_handles = set()
        for entry in roots:
            node_root, win_hwnd = (
                entry if isinstance(entry, tuple) else (entry, getattr(self.desktop, "hwnd", 0))
            )
            if win_hwnd and win_hwnd in seen_handles and isinstance(entry, tuple):
                continue
            if win_hwnd:
                seen_handles.add(win_hwnd)
            for ctrl in _walk(node_root, 18):
                if ctrl.ControlTypeName not in {"ButtonControl", "MenuItemControl"}:
                    continue
                if not _visible(ctrl):
                    continue
                name_low = (ctrl.Name or "").strip().casefold()
                aid_low = (getattr(ctrl, "AutomationId", "") or "").strip().casefold()
                if (
                    name_low in wanted
                    or any(name_low.startswith(w + " ") for w in wanted)
                    or any(tok in aid_low for tok in ("endcall", "end_call", "hangup", "leavecall"))
                ):
                    return ctrl, win_hwnd
        return None, 0

    def _end_call(self, *, web=False, decline=False):
        labels = _DECLINE_CALL_LABELS if decline else _END_CALL_LABELS
        button, win_hwnd = self._find_call_button(labels)
        if button is None:
            self._open(web)
            button, win_hwnd = self.desktop.wait(
                lambda: self._find_call_button(labels)
                if self._find_call_button(labels)[0] is not None
                else None,
                "No active WhatsApp call button found to end.",
                4,
            )
        if win_hwnd and getattr(self.desktop, "hwnd", 0) != win_hwnd:
            set_fg = getattr(self.auto, "SetForegroundWindow", None)
            if callable(set_fg):
                set_fg(win_hwnd)
            self.desktop.hwnd = win_hwnd
        self.desktop.check()
        pattern = button.GetPattern(self.auto.PatternId.InvokePattern)
        if pattern:
            pattern.Invoke()
        else:
            box = button.BoundingRectangle
            self.auto.Click((box.left + box.right) // 2, (box.top + box.bottom) // 2, waitTime=0.3)
        return "WhatsApp · Call declined" if decline else "WhatsApp · Call ended"

    def _menu(self, label=None):
        self._check()
        menus = [
            c
            for c in _walk(self.document, 18)
            if c.ControlTypeName == "MenuControl" and not c.IsOffscreen
        ]
        if not label:
            return bool(menus)
        # Reactions and message options appear simultaneously as separate menus.
        return _one(
            menu for menu in menus if _control(menu, {label}, "MenuItemControl")
        )

    def _option(self, target, label, *, inside=None):
        if self._menu():
            raise DesktopError("Close the open menu in WhatsApp first.")
        self._click(target, right=True, inside=inside)
        menu = self.desktop.wait(
            lambda: self._menu(label),
            "That option isn’t available in the WhatsApp menu.",
        )
        item = _control(menu, {label}, "MenuItemControl")
        if not item:
            raise DesktopError("That option is unavailable here. No change made.")
        return item

    def _chat_row(self, name):
        self._check()
        side = next(
            (c for c in _walk(self.document, 18) if c.AutomationId == "pane-side"), None
        )
        if not side:
            return None
        grid = _one(c for c in _walk(side) if c.ControlTypeName == "DataGridControl")
        if not grid:
            return None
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
                chats = heading.Name == "Chats"
                continue
            if not chats or row.IsOffscreen:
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
            if not cell or not cell.GetChildren():
                continue
            title = "".join(
                c.Name
                for c in _walk(cell.GetChildren()[0])
                if c.ControlTypeName == "TextControl"
            )
            if title == name:
                matches.append(row)
        return _one(matches)

    def _manage(self, name, action):
        def search():
            self._check()
            return _one(
                c
                for c in _walk(self.document, 18)
                if c.ControlTypeName == "EditControl"
                and c.Name.startswith("Search or start")
                and _visible(c)
            )

        box = self.desktop.wait(search, "Open the WhatsApp Chats tab and clear search.")
        value = box.GetValuePattern()
        if not value or value.Value:
            raise DesktopError("Clear WhatsApp search before managing a chat.")
        self._check()
        value.SetValue(name)
        try:
            self.desktop.cancel.wait(0.6)
            row = self.desktop.wait(
                lambda: self._chat_row(name), "No unique existing WhatsApp chat found."
            )
            if value.Value != name:
                raise DesktopError("WhatsApp search changed. Stopped.")
            return self._manage_row(row, name, action)
        finally:
            if (
                not self.desktop.cancel.is_set()
                and self.auto.GetForegroundWindow() == self.desktop.hwnd
                and value.Value == name
            ):
                value.SetValue("")

    def _manage_row(self, row, name, action):
        label = _CHAT[action]
        item = self._option(row, label)
        current = self._chat_row(name)
        if not current or not self.auto.ControlsAreSame(current, row):
            raise DesktopError("WhatsApp chat list changed. Stopped.")
        self._invoke(item)
        self.desktop.wait(
            lambda: not self._menu(), "Check the chat menu before retrying."
        )
        return f"WhatsApp · {label} requested"

    def _find_call_button(self, labels):
        wanted = {item.casefold() for item in labels}
        roots = []
        if hasattr(self, "document") and self.document is not None:
            roots.append(self.document)
        get_root = getattr(self.auto, "GetRootControl", None)
        get_procs = getattr(self.auto, "GetProcesses", None)
        wa_pids = set()
        if callable(get_procs):
            wa_names = {
                "whatsapp.root.exe",
                "whatsapp.exe",
                "whatsappdesktop.exe",
                "applicationframehost.exe",
            }
            wa_pids = {
                p.pid
                for p in get_procs(False)
                if getattr(p, "exeName", "").lower() in wa_names
            }
        if callable(get_root):
            root_ctrl = get_root()
            if root_ctrl is not None:
                for win in root_ctrl.GetChildren():
                    if not getattr(win, "NativeWindowHandle", 0) or win.IsOffscreen:
                        continue
                    title = (getattr(win, "Name", "") or "").lower()
                    if win.ProcessId in wa_pids or "whatsapp" in title:
                        roots.append((win, win.NativeWindowHandle))

        seen_handles = set()
        for entry in roots:
            node_root, win_hwnd = (
                entry if isinstance(entry, tuple) else (entry, getattr(self.desktop, "hwnd", 0))
            )
            if win_hwnd and win_hwnd in seen_handles and isinstance(entry, tuple):
                continue
            if win_hwnd:
                seen_handles.add(win_hwnd)
            for ctrl in _walk(node_root, 18):
                if ctrl.ControlTypeName not in {"ButtonControl", "MenuItemControl"}:
                    continue
                if not _visible(ctrl):
                    continue
                name_low = (ctrl.Name or "").strip().casefold()
                aid_low = (getattr(ctrl, "AutomationId", "") or "").strip().casefold()
                if (
                    name_low in wanted
                    or any(name_low.startswith(w + " ") for w in wanted)
                    or any(tok in aid_low for tok in ("endcall", "end_call", "hangup", "leavecall"))
                ):
                    return ctrl, win_hwnd
        return None, 0

    def _end_call(self, *, web=False, decline=False):
        labels = _DECLINE_CALL_LABELS if decline else _END_CALL_LABELS
        button, win_hwnd = self._find_call_button(labels)
        if button is None:
            self._open(web)
            button, win_hwnd = self.desktop.wait(
                lambda: self._find_call_button(labels)
                if self._find_call_button(labels)[0] is not None
                else None,
                "No active WhatsApp call button found to end.",
                4,
            )
        if win_hwnd and getattr(self.desktop, "hwnd", 0) != win_hwnd:
            set_fg = getattr(self.auto, "SetForegroundWindow", None)
            if callable(set_fg):
                set_fg(win_hwnd)
            self.desktop.hwnd = win_hwnd
        self.desktop.check()
        pattern = button.GetPattern(self.auto.PatternId.InvokePattern)
        if pattern:
            pattern.Invoke()
        else:
            box = button.BoundingRectangle
            self.auto.Click((box.left + box.right) // 2, (box.top + box.bottom) // 2, waitTime=0.3)
        return "WhatsApp · Call declined" if decline else "WhatsApp · Call ended"

    def _dialog(self):
        return _one(
            c
            for c in _walk(self.document, 18)
            if c.LocalizedControlType in {"dialog", "alert dialog"}
            and not c.IsOffscreen
        )

    def _last_text(self, main):
        self._check()
        scrolls = [
            c.GetPattern(self.auto.PatternId.ScrollPattern) for c in _walk(main, 4)
        ]
        if any(
            p and p.VerticallyScrollable and p.VerticalScrollPercent < 99.99
            for p in scrolls
        ) or _control(
            main, {"Scroll to bottom", "Scroll to the bottom", "Go to latest message"}
        ):
            raise DesktopError("Scroll to the latest message before deleting.")
        rows = [
            c
            for c, depth in self.auto.WalkControl(main, maxDepth=8)
            if c.ControlTypeName == "DataItemControl"
            and c.LocalizedControlType == "row"
        ]
        if not rows or rows[-1].IsOffscreen:
            raise DesktopError("The latest message is not visible. Nothing deleted.")
        if any(r.IsOffscreen for r in rows) and not any(
            p and p.VerticallyScrollable for p in scrolls
        ):
            raise DesktopError("Couldn’t verify the bottom of this chat.")
        for row in reversed(rows):
            if row.IsOffscreen:
                break
            text = _sender_text(row, self.auto)
            if text:
                return row, text
        raise DesktopError("No verified outgoing text is visible. Nothing deleted.")

    def _delete(self, name, action):
        main = self._verified_main(name)
        row, text = self._last_text(main)
        before = text.Name
        item = self._option(text, "Delete", inside=row)
        current, body = self._last_text(self._verified_main(name))
        if not self.auto.ControlsAreSame(row, current) or body.Name != before:
            raise DesktopError("Latest text changed. Nothing deleted.")
        self._invoke(item)

        def confirmation():
            self._check()
            dialog = self._dialog()
            if not dialog:
                return None
            if not any(
                re.fullmatch(r"delete (?:this |1 )?message\??", c.Name.strip(), re.I)
                for c in _walk(dialog)
            ):
                return None
            return dialog

        dialog = self.desktop.wait(
            confirmation, "No single-message confirmation found. Check WhatsApp."
        )
        choice = _control(dialog, {_DELETE[action]})
        if not choice:
            raise DesktopError("Requested delete option unavailable. Nothing deleted.")
        self._invoke(choice)
        self.desktop.wait(lambda: not self._dialog(), "Check WhatsApp before retrying.")
        return "WhatsApp · " + _DELETE[action] + " requested"

    def perform(self, request: WhatsAppAction):
        if request.action in {"end_call", "decline_call"}:
            return self._end_call(
                web=request.web, decline=request.action == "decline_call"
            )
        self._open(request.web)
        action = request.action
        if action in _TABS.values():
            if action in {"All", "Unread", "Groups", "Favourites"}:
                self._tab("Chats")
            return self._tab(action)
        if action == "view_status":
            return self._status(request.contact)
        self._tab("Chats")
        if action in _CHAT:
            name = self._select(request.contact, open_chat=False)
            return self._manage(name, action)
        name = self._select(request.contact)
        self.desktop.wait(
            lambda: self._chat(name), "Couldn’t verify the WhatsApp chat."
        )
        if action == "chat":
            return "WhatsApp · Chat opened"
        if action in _CALLS:
            return self._call(name, action)
        if action in _DELETE:
            return self._delete(name, action)
        raise DesktopError("Unsupported WhatsApp command.")
