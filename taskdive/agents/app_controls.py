"""Resolve explicit, named Windows controls from the current accessibility tree."""

from __future__ import annotations

import re
from collections import deque
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from taskdive.agents.control_memory import ControlMemory

from taskdive.agents.app_launcher import (
    AppLaunchError,
    DesktopAppResolver,
    execute_launch_resolution,
    is_safe_app_launch_target,
)
from taskdive.agents.desktop_language import (
    DesktopError,
    NON_REQUEST,
    POLITE,
    RejectedCommand,
)
from taskdive.agents.desktop_plan import APPS


@dataclass(frozen=True, repr=False)
class ControlRequest:
    app: str
    operation: str
    label: str = ""
    value: str = ""
    hwnd: int | None = None


_ACTION = (
    r"(?:click|press|tap|choose|select|pick|expand|collapse|toggle|enable|disable|"
    r"turn on|turn off|switch on|switch off|switch to|open the) "
)
_KINDS = {
    "ButtonControl",
    "MenuItemControl",
    "TabItemControl",
    "RadioButtonControl",
    "CheckBoxControl",
    "HyperlinkControl",
    "SplitButtonControl",
    "ComboBoxControl",
    "TreeItemControl",
    "ListItemControl",
}
_DIRECTIONS = {
    "turn on": True,
    "enable": True,
    "switch on": True,
    "turn off": False,
    "switch off": False,
    "disable": False,
}


def parse_control(command: str, *, foreground=None) -> ControlRequest | None:
    """Bind the literal requested label to an app. Never derive an action from UI text."""
    if not command.isprintable() or len(command) > 800:
        return None
    text = POLITE.sub("", command.strip()).strip(" .?!")
    verbs = rf"(?:{_ACTION}|type |enter |fill |set |search for |look up )"
    m = re.fullmatch(
        rf"(?:open|launch|start) (.+?)(?:,? (?:and then|and|then) |, )({verbs}.+)",
        text,
        re.I,
    ) or re.fullmatch(rf"(?:in|on) (.+?)[, ]+({verbs}.+)", text, re.I)
    if m:
        app, request = m.groups()
    elif m := re.fullmatch(r"(?:in|on) (.+?)[, ]+(?:open|show|go to) (.+)", text, re.I):
        app, request = m[1], "open the " + m[2]
    elif m := re.fullmatch(rf"({verbs}.+) (?:in|on|inside) (.+)", text, re.I):
        request, app = m.groups()
    else:
        return None
    if re.fullmatch(r"whats\s?app?(?: web)?", app, re.I) and re.match(
        r"^(?:type|enter|fill|set) ", request, re.I
    ):
        raise RejectedCommand("Use Send with one named WhatsApp contact.")
    if re.match(r"^select (?:all|everything)\b", request, re.I):
        return None
    if match := re.fullmatch(r"(?:search for|look up) (.+)", request, re.I):
        operation, label, value = "search", "Search", match[1].strip('"')
        if not value or re.search(
            r"\b(?:then|and (?:click|open|send|delete))\b", value, re.I
        ):
            raise RejectedCommand("Use one search query at a time.")
    elif re.match(r"^(?:type|enter|fill|set) ", request, re.I):
        field = re.fullmatch(
            r'(?:type|enter) "([^"]+)" (?:in|into) (?:the )?(.+)', request, re.I
        )
        assignment = re.fullmatch(
            r'(?:set|fill) (?:the )?(.+?) (?:to|with) "([^"]+)"', request, re.I
        )
        if field:
            value, label = field.groups()
        elif assignment:
            label, value = assignment.groups()
        else:
            return None
        operation = "fill"
    else:
        verb = re.match(_ACTION, request, re.I)
        if not verb:
            return None
        operation = verb[0].strip().lower()
        label = re.sub(r"^the ", "", request[verb.end() :], flags=re.I)
        value = ""
    label = label.strip().strip('"')
    if (
        not _name(label)
        or re.match(r"^(?:can|could|may|should) i\b", command.strip(), re.I)
        or len(label) > 120
        or len(value) > 512
        or not is_safe_app_launch_target(app)
        or NON_REQUEST.search(app)
        or NON_REQUEST.search(label)
        or re.search(
            r"\b(?:then|and then|or|and (?:click|press|type|open|delete|send))\b",
            app + " " + label,
            re.I,
        )
    ):
        raise RejectedCommand("Specify one application and one exact visible control.")
    hwnd = None
    if app.casefold() in {
        "this app",
        "this window",
        "the current app",
        "the current window",
    }:
        if not foreground:
            raise RejectedCommand("Focus the application before opening TaskDive.")
        hwnd = foreground
    return ControlRequest(app, operation, label, value, hwnd)


def _name(text):
    return " ".join(text.casefold().replace("&", "").rstrip(".…").split())


def _ident(text):
    return re.sub(r"[\W_]+", "", text.casefold())


def _window_matches(desktop, window, app, plan=None):
    if not window or not window.NativeWindowHandle:
        return False
    native = next((key for key, names in APPS.items() if app.casefold() in names), None)
    if native:
        return desktop.identify(window) == native
    pid = window.ProcessId
    exe = next(
        (p.exeName for p in desktop.auto.GetProcesses(False) if p.pid == pid), ""
    )
    if not exe:
        return False
    if plan and plan.kind == "exe":
        return exe.casefold() == Path(plan.executable).name.casefold()
    return _ident(Path(exe).stem) == _ident(app.removesuffix(".exe"))


def _document(window, origin):
    """Only match top-level visible documents of a catalog HTTPS origin."""
    queue = deque([window])
    for _ in range(600):
        if not queue:
            break
        c = queue.popleft()
        if c.ControlTypeName == "DocumentControl":
            value = c.GetValuePattern()
            if value and not c.IsOffscreen and _origin(value.Value) == origin:
                return c
            continue
        if c.ControlTypeName not in {"EditControl", "TextControl", "ImageControl"}:
            queue.extend(c.GetChildren())
    return None


def _origin(url):
    parsed = urlsplit(url)
    return parsed.netloc.casefold() if parsed.scheme == "https" else None


def _bind_web(desktop, plan, *, new_page=False, matches=None):
    origin = _origin(plan.url)
    if not origin:
        raise DesktopError("Invalid catalog site.")

    def active():
        window = desktop.auto.GetForegroundControl()
        if not window or not window.NativeWindowHandle:
            return None
        pid = window.ProcessId
        if not any(
            p.pid == pid
            and p.exeName.casefold() == Path(plan.executable).name.casefold()
            for p in desktop.auto.GetProcesses(False)
        ):
            return None
        document = _document(window, origin)
        if document and (matches is None or matches(document.GetValuePattern().Value)):
            desktop.hwnd = window.NativeWindowHandle
            return document
        return None

    if not new_page:
        current = active()
        if current:
            return current
    desktop.check()
    execute_launch_resolution(plan)
    return desktop.wait(
        active, "Couldn’t verify the requested page. Check the browser.", 15
    )


_SEARCH_ROUTES = {
    "www.youtube.com": ("/results", "search_query"),
    "www.google.com": ("/search", "q"),
    "www.bing.com": ("/search", "q"),
    "duckduckgo.com": ("/", "q"),
    "github.com": ("/search", "q"),
}


def _search_page(desktop, plan, query):
    host = _origin(plan.url)
    path, parameter = _SEARCH_ROUTES[host]
    url = f"https://{host}{path}?" + urlencode({parameter: query})

    def matches(current):
        parsed = urlsplit(current)
        return (
            _origin(current) == host
            and parsed.path == path
            and parse_qs(parsed.query).get(parameter) == [query]
        )

    return _bind_web(
        desktop, plan.model_copy(update={"args": [url]}), new_page=True, matches=matches
    )


def _bind(desktop, app, *, plan=None, search=None):
    desktop.check()
    current = desktop.auto.GetForegroundControl()
    if _window_matches(desktop, current, app):
        desktop.hwnd = current.NativeWindowHandle
        return current
    native = next((key for key, names in APPS.items() if app.casefold() in names), None)
    if native:
        desktop.open_app(native)
        desktop.check()
        return desktop.auto.ControlFromHandle(desktop.hwnd)
    try:
        plan = plan or DesktopAppResolver().resolve_launch_plan(app)
    except AppLaunchError as exc:
        raise DesktopError("Couldn’t locate that application on this PC.") from exc
    # The general app launcher can suggest approximate matches. Never operate
    # a control in a fuzzy match or an unrelated browser tab.
    if plan.kind == "browser_url":
        if search and _origin(plan.url) in _SEARCH_ROUTES:
            return _search_page(desktop, plan, search)
        return _bind_web(desktop, plan)
    if _ident(plan.display_name) != _ident(app.removesuffix(".exe")):
        raise DesktopError("Use the exact installed desktop app name.")
    desktop.check()
    execute_launch_resolution(plan)

    def active():
        window = desktop.auto.GetForegroundControl()
        if _window_matches(desktop, window, app, plan):
            return window
        return None

    window = desktop.wait(active, "Couldn’t verify the requested application.", 10)
    desktop.hwnd = window.NativeWindowHandle
    return window


def _find(desktop, root, request):
    queue = deque([root])
    seen = 0
    found = None
    kinds = {"EditControl"} if request.operation in {"fill", "search"} else _KINDS
    while queue:
        desktop.check()
        control = queue.popleft()
        seen += 1
        if seen > 1100:
            raise DesktopError("Too many controls. Narrow the view before retrying.")
        if control.IsOffscreen:
            continue
        if (
            control.ControlTypeName in kinds
            and _matches(control, request)
            and control.IsEnabled
        ):
            if found is not None:
                raise DesktopError(
                    "Multiple controls match. Narrow the view and try again."
                )
            found = control
        if (
            control is not root
            and control.ControlTypeName == "DocumentControl"
            and root.ControlTypeName == "DocumentControl"
        ):
            continue
        if control.ControlTypeName not in {
            "EditControl",
            "TextControl",
            "ImageControl",
        }:
            queue.extend(control.GetChildren())
    return found


def _matches(control, request):
    name = _name(control.Name)
    if request.operation == "search":
        return name in {
            "search",
            "search box",
            "search field",
            "search " + _name(request.app),
            "search in " + _name(request.app),
        }
    if name == _name(request.label):
        return True
    kind = (
        control.ControlTypeName.removesuffix("Control").removesuffix("Item").casefold()
    )
    return bool(name) and f"{name} {kind}" == _name(request.label)


def _check_root(desktop, root, origin):
    desktop.check()
    if origin:
        value = root.GetValuePattern()
        if root.IsOffscreen or not value or _origin(value.Value) != origin:
            raise DesktopError("Website changed. Stopped.")
    elif not desktop.auto.ControlsAreSame(
        desktop.auto.ControlFromHandle(desktop.hwnd), root
    ):
        raise DesktopError("Application changed. Stopped.")


def _memory(desktop, origin):
    if origin:
        return ControlMemory(origin)
    pid = desktop.auto.ControlFromHandle(desktop.hwnd).ProcessId
    name = next(
        (p.exeName for p in desktop.auto.GetProcesses(False) if p.pid == pid), "unknown"
    )
    return ControlMemory(name)


def bind_controls(desktop, request):
    if request.hwnd:
        desktop.hwnd = request.hwnd
        desktop.check()
        root = desktop.auto.ControlFromHandle(request.hwnd)
    else:
        root = _bind(
            desktop, request.app,
            search=request.value if request.operation == "search" else None,
        )
    origin = (
        _origin(root.GetValuePattern().Value)
        if root.ControlTypeName == "DocumentControl"
        else None
    )
    return root, origin


def control_action(desktop, request):
    return control_sequence(desktop, (request,))


def control_sequence(desktop, requests):
    """Bind once, re-read the UI after each action and never relaunch between steps."""
    first = requests[0]
    root, origin = bind_controls(desktop, first)
    for index, request in enumerate(requests):
        if (request.app, request.hwnd) != (first.app, first.hwnd):
            raise DesktopError("Keep the actions in one application.")
        desktop.check()
        if index and origin:
            window = desktop.auto.ControlFromHandle(desktop.hwnd)
            root = desktop.wait(
                lambda: _document(window, origin), "The website changed. Stopped."
            )
        if not index and request.operation == "search" and origin in _SEARCH_ROUTES and not request.hwnd:
            _check_root(desktop, root, origin)
            result = "Opened the requested search page"
        else:
            result = _perform_control(desktop, request, root, origin)
    return result


def _perform_control(desktop, request, root, origin):
    def locate():
        _check_root(desktop, root, origin)
        return _find(desktop, root, request)

    control = desktop.wait(
        locate,
        "No unique matching control is visible.",
        3,
    )
    auto = desktop.auto
    op = request.operation

    def check():
        _check_root(desktop, root, origin)
        if (
            not control.IsEnabled
            or control.IsOffscreen
            or not _matches(control, request)
        ):
            raise DesktopError("The application or control changed. Stopped.")

    check()
    if op in {"fill", "search"}:
        if control.IsPassword:
            raise DesktopError("Password fields require manual entry.")
        value = control.GetPattern(auto.PatternId.ValuePattern)
        if not value or value.IsReadOnly or value.Value:
            raise DesktopError("Use an empty, editable text field.")
        check()
        value.SetValue(request.value)
        desktop.wait(
            lambda: value.Value == request.value, "Check the field before retrying."
        )
        if op == "search":
            check()
            button = _find(
                desktop, root, ControlRequest(request.app, "click", "Search")
            )
            before = desktop.frame()
            if button and button.ControlTypeName == "ButtonControl":
                pattern = button.GetPattern(auto.PatternId.InvokePattern)
                if not pattern or value.Value != request.value:
                    raise DesktopError("Couldn’t confirm the search button.")
                check()
                if pattern.Invoke() is False:
                    raise DesktopError("The search button did not respond.")
            else:
                control.SetFocus()
                check()
                if not control.HasKeyboardFocus or value.Value != request.value:
                    raise DesktopError("Search field lost focus.")
                auto.SendKeys("{Enter}", waitTime=0.05)
            desktop.wait_for_change(before, "Search submitted but results unconfirmed.")
            return "Search submitted"
        return "Text entered"
    if op in _DIRECTIONS or op == "toggle":
        toggle = control.GetPattern(auto.PatternId.TogglePattern)
        if not toggle or toggle.ToggleState not in (0, 1):
            raise DesktopError("Couldn’t verify the switch state.")
        target = _DIRECTIONS.get(op, not bool(toggle.ToggleState))
        if toggle.ToggleState != target:
            check()
            toggle.Toggle()
            desktop.wait(
                lambda: toggle.ToggleState == target,
                "Couldn’t confirm the new setting.",
            )
        return "Setting enabled" if target else "Setting disabled"
    if op in ("expand", "collapse", "open the"):
        expand = control.GetPattern(auto.PatternId.ExpandCollapsePattern)
        if expand:
            check()
            if op == "collapse":
                expand.Collapse()
            else:
                expand.Expand()
            expected = 0 if op == "collapse" else 1
            desktop.wait(
                lambda: expand.ExpandCollapseState == expected, "Menu state unconfirmed."
            )
            return "Control collapsed" if op == "collapse" else "Control expanded"
        if op != "open the":
            raise DesktopError("That control can’t expand or collapse.")
    memory = _memory(desktop, origin)
    methods = {
        "select": (auto.PatternId.SelectionItemPattern, "Select", "Item selected"),
        "invoke": (auto.PatternId.InvokePattern, "Invoke", "Control invoked"),
        "toggle": (auto.PatternId.TogglePattern, "Toggle", "Switch toggled"),
    }
    key = "activate/" + control.ControlTypeName
    for method in memory.preferred(key, methods):
        pattern_id, action, result = methods[method]
        pattern = control.GetPattern(pattern_id)
        if pattern:
            before = desktop.frame() if method == "invoke" else None
            previous = pattern.ToggleState if method == "toggle" else None
            check()
            if getattr(pattern, action)() is False:
                raise DesktopError("Control action failed. Check the application.")
            if method == "invoke":
                desktop.wait_for_change(before, "Control invoked but no visible result.")
            elif method == "select":
                desktop.wait(lambda: pattern.IsSelected, "Selection unconfirmed.")
            else:
                desktop.wait(lambda: pattern.ToggleState != previous, "Switch unchanged.")
            memory.remember(key, method)
            return result
    raise DesktopError("This control does not expose an accessible action.")
