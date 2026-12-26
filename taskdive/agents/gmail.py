"""One literal Gmail message in a fresh, verified browser compose window."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit
from uuid import uuid4

from taskdive.agents.app_controls import _bind_web, _document, _refreshable, _scan
from taskdive.agents.app_launcher import DesktopAppResolver
from taskdive.agents.desktop_language import DesktopError, POLITE, RejectedCommand

_SITE = r"(?:g ?mail|google mail|mail\.google\.com)(?: web)?"
_PREFIX = re.compile(
    rf"^(?:(?:open|launch|start|go to|bring up|switch to) (?:the )?{_SITE}"
    rf"(?:,? (?:and then|and|then|to) |, | )|(?:in |on |using )?{_SITE}[, :]+)",
    re.I,
)
_SUFFIX = re.compile(rf" (?:in|on|via|using|through|with) {_SITE}[.!?]?$", re.I)
_ADDRESS = re.compile(
    r"[a-z0-9_+%-]+(?:\.[a-z0-9_+%-]+)*@"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}",
    re.I | re.ASCII,
)
_USAGE = "Try “Open Gmail and send hi to name@example.com”. Use one address."
_CHANGED = "Gmail or the draft changed. Check the draft. Nothing was sent."
_UNCERTAIN = "Send attempted once. Check Gmail’s Sent folder before retrying."


@dataclass(frozen=True, repr=False)
class GmailMessage:
    recipient: str
    text: str
    subject: str = ""


def parse_gmail(command: str) -> GmailMessage | None:
    """Only explicit Gmail requests may authorize sending, never planner output."""
    text = POLITE.sub("", command.strip())
    prefix = _PREFIX.match(text)
    suffix = _SUFFIX.search(text)
    if not prefix and not (suffix and re.match(r"^(send|email|mail)\b", text, re.I)):
        return None
    body = text[prefix.end() if prefix else 0 : suffix.start() if suffix else None]
    if not re.search(r"\bsend\b", body, re.I) and not re.match(
        r"^(?:email|mail)\b", body, re.I
    ):
        return None
    if (
        len(command) > 800
        or not command.isprintable()
        or re.match(r"^(?:can|could|may|should) i\b", command.strip(), re.I)
    ):
        raise RejectedCommand(_USAGE)
    verb = re.match(
        r"^(?:please )?(?:send(?: (?:an? )?(?:e-?mail|message))?|email|mail) +",
        body,
        re.I,
    )
    if not verb:
        raise RejectedCommand(_USAGE)
    content = body[verb.end() :].strip()
    subject = ""
    subject_match = re.search(
        r' +with (?:the )?subject +"([^"]{1,140})"$', content, re.I
    )
    if subject_match:
        subject = subject_match[1]
        content = content[: subject_match.start()]
    first = re.fullmatch(
        r"to +(\S+) +(?:saying|reading|that says|with message) +(.+)", content, re.I
    )
    last = re.fullmatch(r"(.+) +to +(\S+)", content, re.I)
    if first:
        recipient, message = first.groups()
    elif last:
        message, recipient = last.groups()
        recipient = recipient.removesuffix(".")
    else:
        raise RejectedCommand(_USAGE)
    message = message.strip()
    quoted = re.fullmatch(r'"([^"]+)"|“([^”]+)”|‘([^’]+)’|\'([^\']+)\'', message)
    if quoted:
        message = next(s for s in quoted.groups() if s is not None)
    elif (
        message.startswith(('"', "“", "'", "‘"))
        or re.search(
            r"\b(?:then|and (?:send|open|email|delete)|with subject|bcc|cc)\b|@",
            message,
            re.I,
        )
        or re.fullmatch(r"(?:a |an )?(?:message|email|mail)", message, re.I)
    ):
        raise RejectedCommand(_USAGE)
    if (
        not _ADDRESS.fullmatch(recipient)
        or len(recipient) > 254
        or len(recipient.split("@")[0]) > 64
        or not message.strip()
        or len(message) > 512
        or (subject and not subject.strip())
    ):
        raise RejectedCommand(_USAGE)
    return GmailMessage(recipient, message, subject)


def _label(node):
    # Gmail adds Unicode direction marks around localized keyboard hints.
    return re.sub(r"[\u202a-\u202e\u2066-\u2069]", "", node.Name).strip().casefold()


def _send_button(node):
    return node.ControlTypeName == "ButtonControl" and re.fullmatch(
        r"send(?:\s*\(ctrl[-+]enter\))?", _label(node)
    )


def _confirmation(node):
    return node.ControlTypeName in {
        "TextControl",
        "StatusBarControl",
        "GroupControl",
    } and re.fullmatch(
        r"(?:your )?message (?:has been )?sent\.?(?: undo)?(?: view message)?",
        _label(node),
    )


def _one(nodes):
    items = list(nodes)
    if len(items) > 1:
        raise DesktopError("Multiple Gmail controls found. Nothing was sent.")
    return items[0] if items else None


def _value(edit, auto):
    value = edit.GetPattern(auto.PatternId.ValuePattern)
    if not value or value.IsReadOnly:
        raise DesktopError("Gmail field is unavailable. Nothing was sent.")
    return value


def _text(edit, auto):
    return _value(edit, auto).Value.rstrip("\r\n")


class GmailSender:
    def __init__(self, desktop):
        self.desktop = desktop
        self.auto = desktop.auto
        self.marker = uuid4().hex

    def _matches(self, url):
        page = urlsplit(url)
        return (
            page.scheme == "https"
            and page.netloc == "mail.google.com"
            and re.fullmatch(r"/mail/(?:u/\d+/)?", page.path)
            and parse_qs(page.query).get("td") == [self.marker]
        )

    def _check(self):
        self.desktop.check()
        if self.root.IsOffscreen or not self._matches(
            self.root.GetValuePattern().Value
        ):
            raise DesktopError(_CHANGED)

    def _active(self):
        self._check()
        window = self.auto.ControlFromHandle(self.desktop.hwnd)
        page = _document(window, "mail.google.com")
        if not page or not self.auto.ControlsAreSame(page, self.root):
            raise DesktopError(_CHANGED)

    def _nodes(self):
        self._active()
        return list(_scan(self.root, limit=600, check=self._check, exhaustive=True))

    @_refreshable
    def _fields(self):
        nodes = self._nodes()

        def find(label, kinds):
            return _one(
                n for n in nodes if n.ControlTypeName in kinds and _label(n) == label
            )

        to = find("to recipients", {"ComboBoxControl", "EditControl"})
        subject = find("subject", {"EditControl"})
        body = find("message body", {"EditControl"})
        if not all((to, subject, body)) or not any(_send_button(c) for c in nodes):
            return None
        if any(
            n.ControlTypeName == "ListItemControl"
            or n.ControlTypeName == "TextControl"
            and "@" in n.Name
            for n in nodes
        ):
            raise DesktopError(_CHANGED)
        if any(_text(c, self.auto) for c in (to, subject, body)):
            raise DesktopError(
                "Gmail draft isn’t empty. Check for an automatic signature."
            )
        return to, subject, body

    def _write(self, field, text):
        self._active()
        value = _value(field, self.auto)
        if value.Value.rstrip("\r\n") or field.IsOffscreen or not field.IsEnabled:
            raise DesktopError(_CHANGED)
        self._check()
        if value.SetValue(text) is False or _text(field, self.auto) != text:
            raise DesktopError("Couldn’t verify the Gmail field. Check the draft.")

    def prepare(self, message):
        """No recipient or message goes in browser history, launch arguments or logs."""
        plan = DesktopAppResolver().resolve_launch_plan("mail.google.com")
        site = urlsplit(plan.url or "")
        if (
            plan.kind != "browser_url"
            or site.scheme != "https"
            or site.netloc != "mail.google.com"
        ):
            raise DesktopError("Couldn’t verify the Gmail browser destination.")
        url = site._replace(
            path="/mail/", query=f"view=cm&fs=1&tf=1&td={self.marker}", fragment=""
        ).geturl()
        try:
            self.root = _bind_web(
                self.desktop,
                plan.model_copy(update={"args": [url]}),
                new_page=True,
                matches=self._matches,
            )
        except DesktopError as exc:
            self.desktop.check()
            raise DesktopError(
                "Open Gmail and sign in to the default account, then retry."
            ) from exc
        to, self.subject, self.body = self.desktop.wait(
            self._fields,
            "Couldn’t find a blank Gmail compose form. Check Gmail.",
            10,
        )
        self._write(to, message.recipient)
        # Blur the exact literal address, never accept the first autocomplete suggestion.
        self._check()
        if _text(to, self.auto) != message.recipient:
            raise DesktopError(_CHANGED)
        self.subject.SetFocus()
        self.desktop.wait(lambda: self.subject.HasKeyboardFocus, _CHANGED)
        if message.subject:
            self._write(self.subject, message.subject)
        self._active()
        self.body.SetFocus()
        self.desktop.wait(lambda: self.body.HasKeyboardFocus, _CHANGED)
        self._write(self.body, message.text)

    @_refreshable
    def _draft_matches(self, message):
        if not self.body.HasKeyboardFocus or any(
            field.IsOffscreen or _text(field, self.auto) != expected
            for field, expected in (
                (self.subject, message.subject),
                (self.body, message.text),
            )
        ):
            raise DesktopError(_CHANGED)
        # The collapsed recipient summary is the sibling immediately before Subject.
        # Require one literal address, never a display name or an autocomplete row.
        row = self.subject.GetParentControl().GetParentControl()
        groups = row.GetChildren()
        if len(groups) != 2 or not self.auto.ControlsAreSame(
            groups[1], self.subject.GetParentControl()
        ):
            return False
        labels = [
            n.Name.strip()
            for n in _scan(groups[0], limit=80, exhaustive=True)
            if n.ControlTypeName == "TextControl" and n.Name.strip()
        ]
        return labels == [message.recipient]

    @_refreshable
    def _verified_button(self, message):
        nodes = self._nodes()
        if not self._draft_matches(message):
            return None
        if any(
            n.ControlTypeName in {"ComboBoxControl", "ListItemControl"}
            or _confirmation(n)
            or _label(n).startswith("remove attachment")
            for n in nodes
        ):
            return None
        return _one(c for c in nodes if _send_button(c) and c.IsEnabled)

    @_refreshable
    def _sent(self):
        nodes = self._nodes()
        return any(_confirmation(n) for n in nodes) and not any(
            _send_button(n) for n in nodes
        )

    def send(self, message):
        self.prepare(message)
        button = self.desktop.wait(
            lambda: self._verified_button(message),
            "Couldn’t verify one exact Gmail recipient. Check the draft.",
            3,
        )
        invoke = button.GetPattern(self.auto.PatternId.InvokePattern)
        if not invoke:
            raise DesktopError("Gmail Send is unavailable. Check the draft.")
        self._active()
        if (
            not button.IsEnabled
            or button.IsOffscreen
            or not _send_button(button)
            or not self._draft_matches(message)
        ):
            raise DesktopError(_CHANGED)
        self._check()
        try:
            if invoke.Invoke() is False:
                raise DesktopError(_UNCERTAIN)
            self.desktop.wait(self._sent, _UNCERTAIN, 6)
        except Exception as exc:
            raise DesktopError(_UNCERTAIN) from exc
        return "Gmail confirmed the message was sent"
