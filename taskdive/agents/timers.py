"""A bounded duration request. Only act on a new, uniquely named Clock timer."""

from dataclasses import dataclass
import re
from uuid import uuid4

from taskdive.agents.app_controls import (
    ControlRequest,
    _activate,
    _check_root,
    _refreshable,
    _scan,
    bind_controls,
)
from taskdive.agents.desktop_language import DesktopError, RejectedCommand


@dataclass(frozen=True)
class Timer:
    seconds: int

    @property
    def duration(self):
        return f"{self.seconds // 3600:02}:{self.seconds // 60 % 60:02}:{self.seconds % 60:02}"


def timer_request(text):
    match = re.fullmatch(
        r"(?:(?:open|launch|start|in|use) (?:the )?(?:windows )?clock(?: app)?(?:,? (?:then|and then|and|to) |,? ))?"
        r"(?:start|set|create|add) (?:a |an |the )?(?:timer (?:for |to )?)?"
        r"(\d{1,5})[ -](seconds?|secs?|minutes?|mins?|hours?|hrs?)(?: timer)?"
        r"(?: (?:in|on) (?:windows )?clock)?",
        text,
        re.I,
    )
    if not match or not re.search(r"\btimer\b", text, re.I):
        return None
    seconds = int(match[1]) * {"s": 1, "m": 60, "h": 3600}[match[2][0].lower()]
    if not 1 <= seconds < 86400:
        raise RejectedCommand(
            "Use a timer between 1 second and 23 hours 59 minutes 59 seconds."
        )
    return Timer(seconds)


def _unique(root, check, predicate):
    matches = [
        node
        for node in _scan(root, check=check, exhaustive=True)
        if node.IsEnabled and predicate(node)
    ]
    if len(matches) > 1:
        raise DesktopError("Multiple matching timer controls. Stopped.")
    return matches[0] if matches else None


def _timer_button(desktop, root, marker, check):
    """Find the exact new card even when only its title is currently visible."""
    scrolled = False
    identity = re.compile(rf"(?:^|,\s*){re.escape(marker)}(?:,|$)")

    @_refreshable
    def button():
        nonlocal scrolled
        check()
        cards = [
            c
            for c in _scan(
                root, check=check, exhaustive=True, include_hidden_items=True
            )
            if c.AutomationId == "TimerViewGrid"
            and identity.search(c.Name)
            and c.IsEnabled
        ]
        if len(cards) > 1:
            raise DesktopError("Multiple matching timers. Check Clock before retrying.")
        if not cards:
            return None
        card = cards[0]
        control = _unique(
            card, check, lambda c: c.AutomationId == "TimerPlayPauseButton"
        )
        if not control and not scrolled:
            scroll = card.GetPattern(desktop.auto.PatternId.ScrollItemPattern)
            if scroll:
                check()
                if not identity.search(card.Name):
                    raise DesktopError("Timer changed during scrolling.")
                scrolled = True
                scroll.ScrollIntoView()
                # The list may recycle both the card and its children.
                # The next poll must start again at the bound Clock window.
        return control

    return button


def start_timer(desktop, request):
    root, origin = bind_controls(desktop, ControlRequest("Clock", "inspect"))
    ids = desktop.auto.PatternId

    def check():
        _check_root(desktop, root, origin)

    def locate(parent, ident):
        check()
        return _unique(parent, check, lambda c: c.AutomationId == ident)

    def require(parent, ident):
        return desktop.wait(
            _refreshable(lambda: locate(parent, ident)),
            "Clock did not expose the requested timer control.",
        )

    tab = require(root, "TimerButton")
    select = tab.GetPattern(ids.SelectionItemPattern)
    if not select:
        raise DesktopError("Couldn’t verify the Timer tab in Clock.")
    if not select.IsSelected:
        check()
        select.Select()
        desktop.wait(lambda: select.IsSelected, "Timer tab did not open.")
    add = require(root, "AddTimerButton")
    _activate(desktop, add, check)

    @_refreshable
    def new_form():
        check()
        current = desktop.auto.GetFocusedControl()
        form = None
        for _ in range(14):
            if not current:
                return None
            if desktop.auto.ControlsAreSame(current, root):
                return form
            if current.AutomationId == "EditFlyout":
                form = current
            current = current.GetParentControl()
        return None

    form = desktop.wait(new_form, "Couldn’t verify the new timer form.")

    def guard():
        current = new_form()
        if not current or not desktop.auto.ControlsAreSame(current, form):
            raise DesktopError("Timer form changed. Stopped.")

    duration = require(form, "DurationPicker")
    name = _unique(
        form,
        guard,
        lambda c: c.ControlTypeName == "EditControl" and c.Name == "Timer name",
    )
    if not name or name.IsPassword:
        raise DesktopError("Timer name field unavailable.")
    marker = "TaskDive " + uuid4().hex[:8]
    values = []
    for control, text in [(duration, request.duration), (name, marker)]:
        value = control.GetPattern(ids.ValuePattern)
        if not value or value.IsReadOnly:
            raise DesktopError("Timer fields unavailable.")
        guard()
        value.SetValue(text)
        desktop.wait(
            lambda: value.Value == text, "Check the timer fields before trying again."
        )
        values.append((value, text))

    def ready():
        guard()
        if any(v.Value != text for v, text in values):
            raise DesktopError("Timer duration or name changed.")

    save = require(form, "PrimaryButton")
    if save.Name != "Save":
        raise DesktopError("Couldn’t identify Save in Clock.")
    _activate(desktop, save, ready)

    button = _timer_button(desktop, root, marker, check)
    start = desktop.wait(
        button, "Timer saved but Start was not visible. Check Clock before retrying.", 8
    )

    def action(control):
        # Clock may prefix the action with the current state, e.g.
        # "Timer paused, Start". Only the final button verb is actionable.
        return control.Name.rsplit(",", 1)[-1].strip()

    if action(start) == "Start":

        def correct_timer():
            fresh = button()
            if (
                not fresh
                or not desktop.auto.ControlsAreSame(fresh, start)
                or action(fresh) != "Start"
            ):
                raise DesktopError("The timer changed. Stopped.")

        _activate(desktop, start, correct_timer)

    @_refreshable
    def running():
        control = button()
        return control and action(control) == "Pause"

    desktop.wait(
        running,
        "Timer start unconfirmed. Check Clock before retrying.",
        8,
    )
    check()
    return f"Timer running · {request.duration}"
