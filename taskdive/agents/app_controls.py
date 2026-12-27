"""Resolve explicit, named Windows controls from the current accessibility tree."""

from __future__ import annotations

import ctypes
import re
import time
from collections import deque
from dataclasses import dataclass, replace
from functools import wraps
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from taskdive.agents.control_memory import ControlMemory

from taskdive.agents.app_launcher import (
    AppLaunchError,
    DesktopAppResolver,
    catalog_hosts,
    execute_launch_resolution,
    is_safe_app_launch_target,
)
from taskdive.agents.desktop_language import (
    DesktopError,
    NON_REQUEST,
    POLITE,
    RejectedCommand,
    UNSAFE,
)
from taskdive.agents.desktop_plan import APPS
from taskdive.agents.goals import SENSITIVE
from taskdive.graph.uia_tree import PANEL_TYPES


@dataclass(frozen=True, repr=False)
class ControlRequest:
    app: str
    operation: str
    label: str = ""
    value: str = ""
    hwnd: int | None = None
    panel: str = ""
    tab: str = ""


class MissingNavigationTarget(DesktopError):
    """The requested destination was never activated in the bound app."""

    def __init__(self, root, origin):
        super().__init__("No unique matching control is visible.")
        self.root, self.origin = root, origin
        self.remaining = ()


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
    "DataItemControl",
    "HeaderItemControl",
    "CustomControl",
}
_PANEL_KIND = r"(?:panel|pane|section|sidebar|toolbar|group|dialog|ribbon)"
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
    # Do not split quoted field contents on words such as "in the ... panel".
    panel = ""
    qualifier = rf'(?:in|inside|within|under) (?:the )?([^",]+?) {_PANEL_KIND}'
    scope = re.match(qualifier + r",\s+", text, re.I)
    if not scope:
        scope = re.search(r"\s+" + qualifier + r"(?=$| (?:in|on) )", text, re.I)
    if scope and text[:scope.start()].count('"') % 2 == 0:
        panel = scope[1].strip()
        text = (text[:scope.start()] + text[scope.end():]).lstrip(", ")
        if not _name(panel) or len(panel) > 120 or NON_REQUEST.search(panel):
            raise RejectedCommand("Name one visible panel.")
    m = re.fullmatch(
        rf"(?:open|launch|start) (.+?)(?:,? (?:and then|and|then) |, )({verbs}.+)",
        text,
        re.I,
    ) or re.fullmatch(rf"(?:in|on) (.+?)[, ]+({verbs}.+)", text, re.I)
    if m:
        app, request = m.groups()
    elif m := re.fullmatch(r"(?:in|on) (.+?)[, ]+(?:open|show|go to) (.+)", text, re.I):
        app, request = m[1], "open the " + m[2]
    elif m := re.fullmatch(rf'({verbs}(?:"[^"]*"|[^"])+) (?:in|on|inside) ([^"]+)', text, re.I):
        request, app = m.groups()
        if panel and re.fullmatch(r'(?:type|enter) "[^"]+"', request, re.I):
            app, request = "this app", text
    elif (foreground and re.match(
        r'^(?:(?:click|tap|choose|expand|collapse|toggle|enable|disable|select|'
        r'turn on|turn off|fill|set) |(?:type|enter) "[^"]+" into )', text, re.I
    )) or (panel and re.match(verbs, text, re.I)):
        app, request = "this app", text
    else:
        return None
    tab = ""
    navigation = re.fullmatch(
        rf'(?:select|switch to|choose|click) (?:the )?([^",]+?) tab,? '
        rf'(?:and then|then|and) ({verbs}.+)', request, re.I,
    )
    if navigation:
        tab, request = navigation.groups()
        if not _name(tab) or len(tab) > 120 or NON_REQUEST.search(tab):
            raise RejectedCommand("Specify one visible tab.")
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
        "current app",
        "current window",
        "this tab",
        "app",
    }:
        if not foreground:
            raise RejectedCommand("Focus the application before opening TaskDive.")
        hwnd = foreground
    return ControlRequest(app, operation, label, value, hwnd, panel, tab)


def _name(text):
    return " ".join(text.casefold().replace("&", "").rstrip(".…").split())


def _ident(text):
    return re.sub(r"[\W_]+", "", text.casefold())


def _app_id(pid):
    """Match packaged applications by identity even when the exe name differs."""
    from ctypes import wintypes

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.restype = wintypes.HANDLE
    handle = kernel.OpenProcess(0x1000, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.ULONG(256)
        value = ctypes.create_unicode_buffer(size.value)
        if kernel.GetApplicationUserModelId(wintypes.HANDLE(handle), ctypes.byref(size), value) == 0:
            return value.value
        return ""
    finally:
        kernel.CloseHandle(wintypes.HANDLE(handle))


def _window_matches(desktop, window, app, plan=None):
    if not window or not window.NativeWindowHandle:
        return False
    native = next((key for key, names in APPS.items() if app.casefold() in names), None)
    if native:
        return desktop.identify(window) == native
    pid = window.ProcessId
    if plan and plan.kind == "aumid":
        if window.ClassName == "ApplicationFrameWindow":
            # Windows may host a UWP app in ApplicationFrameHost.exe. Never
            # bind by the shared host's process or a localized window title.
            children = [c for c in window.GetChildren() if c.ClassName == "Windows.UI.Core.CoreWindow"]
            if len(children) != 1:
                return False
            pid = children[0].ProcessId
        return _app_id(pid).casefold() == plan.executable.casefold()
    exe = next(
        (p.exeName for p in desktop.auto.GetProcesses(False) if p.pid == pid), ""
    )
    if not exe:
        return False
    if plan and plan.kind == "exe":
        return exe.casefold() == Path(plan.executable).name.casefold()
    return _ident(Path(exe).stem) == _ident(app.removesuffix(".exe"))


def _refreshable(lookup):
    """Retry a read when Windows UIA reports an element replaced during rendering."""

    @wraps(lookup)
    def read(*args, **kwargs):
        try:
            return lookup(*args, **kwargs)
        except Exception as exc:
            # COMError isn't available on non-Windows test hosts.
            code = getattr(exc, "hresult", getattr(exc, "winerror", None))
            if code != -2147220991:  # UIA_E_ELEMENTNOTAVAILABLE
                raise
        return None

    return read


@_refreshable
def _document(window, origin):
    """Only match top-level visible documents of a catalog HTTPS origin."""
    # Chromium can keep a previous tab's renderer as a window child. UIA
    # reports it as visible even though it is outside the browser's view.
    children = window.GetChildren()
    views = [c for c in children if getattr(c, "ClassName", "") == "BrowserRootView"]
    queue = deque(views or children)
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

    auto = desktop.auto
    browser = Path(plan.executable).name.casefold()
    previous = auto.GetForegroundWindow()
    can_focus = bool(previous and matches)
    next_check = time.monotonic() + 0.7

    def page(window, pids):
        if not window or not window.NativeWindowHandle or window.ProcessId not in pids:
            return None
        document = _document(window, origin)
        if document and (matches is None or matches(document.GetValuePattern().Value)):
            return document
        return None

    @_refreshable
    def active():
        nonlocal can_focus, next_check
        desktop.check()
        window = auto.GetForegroundControl()
        pids = {
            p.pid for p in auto.GetProcesses(False) if p.exeName.casefold() == browser
        }
        if not window or window.NativeWindowHandle != previous:
            can_focus = False
        document = page(window, pids)
        if document and auto.GetForegroundWindow() == window.NativeWindowHandle:
            desktop.hwnd = window.NativeWindowHandle
            return document
        # A browser may open the new tab behind the app that launched it.
        # Only request focus once for a unique, verified search destination.
        if can_focus and time.monotonic() >= next_check:
            next_check = time.monotonic() + 0.7
            candidates = [
                w
                for w in auto.GetRootControl().GetChildren()
                if w.NativeWindowHandle != previous and page(w, pids)
            ]
            if len(candidates) == 1:
                can_focus = False
                desktop.check()
                if auto.GetForegroundWindow() == previous:
                    candidates[0].SetFocus()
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


def _browser_page(browser, site):
    """Keep a catalog website bound to the requested browser, including verification."""
    resolver = DesktopAppResolver()
    try:
        chosen = resolver.find_available_browser(browser, strict=True)
        if not chosen:
            raise DesktopError("The requested web browser is not installed.")
        plan = resolver.resolve_launch_plan(f"{site} in {browser}")
    except AppLaunchError as exc:
        raise DesktopError("Couldn’t open that site in the requested browser.") from exc
    if plan.kind != "browser_url" or plan.executable.casefold() != chosen[1].casefold():
        raise DesktopError("Couldn’t verify the requested browser and website.")
    return plan


def _browser_request(desktop, request):
    """Never send a native browser search to a random in-page text field."""
    if request.hwnd or request.panel or request.tab:
        return None
    browser = next(
        (
            key
            for key in ("edge", "chrome", "firefox", "brave")
            if request.app.casefold() in APPS[key]
        ),
        None,
    )
    if not browser:
        return None
    if request.operation == "search":
        query = request.value
        site = {
            "edge": "bing.com",
            "chrome": "google.com",
            "firefox": "google.com",
            "brave": "duckduckgo.com",
        }[browser]
        providers = {
            "bing": "bing.com",
            "google": "google.com",
            "youtube": "youtube.com",
            "duckduckgo": "duckduckgo.com",
            "github": "github.com",
        }
        if m := re.fullmatch(
            r"(google|bing|youtube|duckduckgo|github) for (.+)", query, re.I
        ):
            site, query = providers[m[1].casefold()], m[2]
        elif m := re.fullmatch(
            r"(.+?) (?:on|using) (google|bing|youtube|duckduckgo|github)", query, re.I
        ):
            site, query = providers[m[2].casefold()], m[1]
        plan = _browser_page(browser, site)
        return _search_page(desktop, plan, query), _origin(plan.url)
    if request.operation == "open the":
        label = _name(request.label).removesuffix(" website").removeprefix("www.")
        if label in catalog_hosts() or label in catalog_hosts().values():
            plan = _browser_page(browser, label)
            return _bind_web(desktop, plan, new_page=True), _origin(plan.url)
    return None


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
        execute_flag = plan.kind == "browser_url"
    except AppLaunchError as exc:
        raise DesktopError(str(exc)) from exc
    # The general app launcher can suggest approximate matches. Never operate
    # a control in a fuzzy match or an unrelated browser tab.
    if execute_flag:
        if search and _origin(plan.url) in _SEARCH_ROUTES:
            return _search_page(desktop, plan, search)
        try:
            return _bind_web(desktop, plan)
        except AppLaunchError as exc:
            raise DesktopError(str(exc)) from exc
    if plan.kind in {"file", "folder"}:
        raise DesktopError("Open the file first, then use ‘in this app’.")
    if _ident(plan.display_name) != _ident(app.removesuffix(".exe")):
        raise DesktopError("Use the exact installed desktop app name.")
    if plan.kind == "aumid" and _window_matches(desktop, current, app, plan):
        desktop.hwnd = current.NativeWindowHandle
        return current
    desktop.check()
    try:
        execute_launch_resolution(plan)
    except AppLaunchError as exc:
        raise DesktopError(str(exc)) from exc

    restored = False

    @_refreshable
    def active():
        nonlocal restored
        window = desktop.auto.GetForegroundControl()
        if _window_matches(desktop, window, app, plan):
            return window
        if plan.kind == "aumid" and not restored:
            from taskdive.agents.executor import _focus_win32_window

            # Minimized UWP hosts can have an empty UIA tree. A title can
            # identify a candidate to restore, never authorize input. Verify
            # the child app ID on the next observation before binding.
            windows = [w for w in desktop.auto.GetRootControl().GetChildren()
                       if w.NativeWindowHandle and w.ClassName == "ApplicationFrameWindow"
                       and w.Name == plan.display_name]
            if len(windows) == 1:
                desktop.check()
                restored = True
                _focus_win32_window(windows[0].NativeWindowHandle)
        return None

    window = desktop.wait(active, "Couldn’t verify the requested application.", 10)
    desktop.hwnd = window.NativeWindowHandle
    return window


def _scan(root, limit=1400, *, check=None, exhaustive=False, panel="", nested=False,
          include_hidden_items=False):
    """Walk visible controls, including links nested inside accessible headings."""
    queue = deque([(root, not panel)])
    panel = _name(panel)
    while queue:
        if not limit:
            if exhaustive:
                raise DesktopError(
                    "Too many controls. Narrow the view before retrying."
                )
            return
        limit -= 1
        if check and limit % 16 == 0:
            check()
        control, scoped = queue.popleft()
        kind = control.ControlTypeName
        if (
            kind == "DocumentControl"
            and control is not root
            and root.ControlTypeName == kind
        ):
            continue
        if control.IsOffscreen and kind not in {"GroupControl", "PaneControl"} and not (
            include_hidden_items and kind == "DataItemControl"
        ):
            continue
        if scoped:
            yield control
        elif kind in PANEL_TYPES:
            name = _name(control.Name)
            scoped = name == panel or bool(
                re.fullmatch(rf"{re.escape(panel)} {_PANEL_KIND}", name)
            )
        if (nested and kind == "ButtonControl") or kind not in {
            "EditControl",
            "ImageControl",
            "HyperlinkControl",
            "ButtonControl",
        }:
            queue.extend((child, scoped) for child in control.GetChildren())


def _pointer_click(desktop, control, check):
    """Click only if a fresh hit test still belongs to the same accessible target."""
    check()
    rect = control.BoundingRectangle
    if rect.left >= rect.right or rect.top >= rect.bottom:
        raise DesktopError("The control has no visible click target.")

    def hits_target(px, py):
        check()
        if (
            control.BoundingRectangle != rect
            or not control.IsEnabled
            or control.IsOffscreen
        ):
            raise DesktopError("The control moved or became unavailable.")
        node = desktop.auto.ControlFromPoint(px, py)
        for _ in range(12):
            if not node:
                break
            if desktop.auto.ControlsAreSame(node, control):
                return True
            if node.ControlTypeName in _KINDS | {"DocumentControl", "WindowControl"}:
                break
            node = node.GetParentControl()
        return False

    def verify(px, py):
        if not hits_target(px, py):
            raise DesktopError("Another control covers the requested target.")

    # Partially occluded controls often have a badge or child button at the centre.
    for u, v in ((2, 2), (1, 2), (3, 2), (2, 1), (2, 3)):
        x = rect.left + (rect.right - rect.left) * u // 4
        y = rect.top + (rect.bottom - rect.top) * v // 4
        if hits_target(x, y):
            break
    else:
        raise DesktopError("Another control covers the requested target.")
    backend = desktop.input
    previous = backend.verify_point
    backend.verify_point = verify
    try:
        backend.move_to(x, y, duration=0.06)
        backend.click(x, y)
    finally:
        backend.verify_point = previous


def _activate(desktop, control, check):
    """Use a single action. Never retry a dispatched click on a slow response."""
    name = control.Name

    def validate():
        check()
        if control.IsOffscreen or not control.IsEnabled or control.Name != name:
            raise DesktopError("The requested control changed.")

    pattern = control.GetPattern(desktop.auto.PatternId.InvokePattern)
    validate()
    if pattern:
        if pattern.Invoke() is False:
            raise DesktopError("The application rejected the action.")
    else:
        _pointer_click(desktop, control, validate)


def _find(desktop, root, request):
    found = None
    kinds = {"EditControl"} if request.operation in {"fill", "search"} else _KINDS
    if request.operation == "select_tab":
        kinds = {"TabItemControl"}
    if request.operation == "open_result":
        kinds = {
            "HyperlinkControl",
            "ListItemControl",
            "DataItemControl",
            "TreeItemControl",
        }
    for control in _scan(root, check=desktop.check, exhaustive=True, panel=request.panel):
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
    return found


def _label(node):
    """Prefer the actual accessible label. Never use field contents as a label."""
    name = node.Name.strip()
    if name:
        return name
    label = getattr(node, "LabeledBy", None)
    if label:
        return label.Name.strip()
    ident = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", getattr(node, "AutomationId", "").replace("_", " "))
    return re.sub(
        r" (?:button|toggle|tab|item|field|edit)$", "", ident, flags=re.I
    ).strip()


def _matches(control, request):
    name = _name(_label(control))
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
    if control.ControlTypeName == "EditControl" and name:
        return _name(request.label) in {f"{name} field", f"{name} box"}
    if request.operation in {"switch to", "select", "open the", "choose"}:
        mode = _name(request.label).removesuffix(" mode")
        if name == mode or (
            request.app.casefold() in APPS["calculator"]
            and name == mode + " calculator"
        ):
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


def _open_tab(desktop, root, origin, request):
    tab_request = ControlRequest(request.app, "select_tab", request.tab)
    tab = desktop.wait(lambda: _find(desktop, root, tab_request), "Tab not visible.", 3)
    patterns = desktop.auto.PatternId
    selection = tab.GetPattern(patterns.SelectionItemPattern)
    if selection:
        def selected():
            return selection.IsSelected

        activate = selection.Select
    else:
        # Some Qt providers expose Invoke and put the active page's name
        # on the tab strip instead of implementing SelectionItem.
        invoke = tab.GetPattern(patterns.InvokePattern)
        parent = tab.GetParentControl()
        if not invoke or not parent or parent.ControlTypeName != "TabControl":
            raise DesktopError("Couldn’t verify tab selection.")

        def selected():
            return _name(parent.Name) == _name(request.tab)

        activate = invoke.Invoke

    _check_root(desktop, root, origin)
    if not selected():
        activate()
        desktop.wait(selected, "Tab did not open.")
    _check_root(desktop, root, origin)
    return selected


def bind_controls(desktop, request):
    if request.hwnd:
        desktop.hwnd = request.hwnd
        desktop.check()
        root = desktop.auto.ControlFromHandle(request.hwnd)
    else:
        root = _bind(
            desktop,
            request.app,
            search=request.value if request.operation == "search" and not (request.panel or request.tab) else None,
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
    page = _browser_request(desktop, first)
    if page is not None:
        root, origin = page
    else:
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
        if not index and page is not None:
            _check_root(desktop, root, origin)
            result = "Opened the requested search page" if request.operation == "search" else "Website opened"
        elif (
            not index
            and request.operation == "search"
            and not (request.panel or request.tab)
            and origin in _SEARCH_ROUTES
            and not request.hwnd
        ):
            _check_root(desktop, root, origin)
            result = "Opened the requested search page"
        else:
            try:
                result = _perform_control(desktop, request, root, origin)
            except MissingNavigationTarget as exc:
                # The successful prefix must never be dispatched twice.
                exc.remaining = requests[index:]
                raise
    return result


def _input_stamp():
    """Last Windows input timestamp. No key or pointer events are recorded."""
    if not hasattr(ctypes, "windll"):
        return None
    info = (ctypes.c_uint32 * 2)(8, 0)
    if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(info)):
        return info[1]
    return None


def background_action(desktop, request):
    """Address one already open app through stateful UIA patterns only."""
    auto = desktop.auto
    foreground = auto.GetForegroundWindow()
    desktop.check()
    matches = [
        window for window in auto.GetRootControl().GetChildren()
        if _window_matches(desktop, window, request.app)
    ]
    if len(matches) != 1:
        raise DesktopError("Keep exactly one matching app open for background actions.")
    root = matches[0]

    def guard():
        desktop.check()
        if (
            auto.GetForegroundWindow() != foreground
            or not auto.ControlsAreSame(auto.ControlFromHandle(root.NativeWindowHandle), root)
            or not _window_matches(desktop, root, request.app)
        ):
            raise DesktopError("Focus or the background window changed. Stopped.")

    stamp = _input_stamp()
    original = auto.ControlFromHandle(foreground) if foreground else None
    result = _perform_control(desktop, request, root, None, background_guard=guard)
    desktop.check()
    # Some UIA providers activate their window while applying a pattern. Return
    # focus only after a verified action and only if the operator has not acted.
    if (
        original and stamp is not None and root.NativeWindowHandle != foreground
        and auto.GetForegroundWindow() == root.NativeWindowHandle
        and auto.ControlsAreSame(auto.ControlFromHandle(foreground), original)
        and auto.ControlsAreSame(auto.GetForegroundControl(), root)
        and _input_stamp() == stamp
    ):
        desktop.restore_background_focus(foreground, root.NativeWindowHandle, stamp)
    guard()
    return result


_NAVIGATION = {
    "open navigation", "open navigation menu", "navigation menu", "open menu",
    "show navigation", "show sidebar", "open sidebar", "main menu", "more options",
}


def _reveal_navigation(desktop, root, guard):
    """Open at most one known menu. Reread the tree before addressing its items."""
    menus = [
        c for c in _scan(root, check=desktop.check, exhaustive=True)
        if c.ControlTypeName == "ButtonControl" and c.IsEnabled
        and _name(c.Name) in _NAVIGATION
    ]
    if len(menus) == 1:
        menu = menus[0]
        pattern = menu.GetPattern(desktop.auto.PatternId.ExpandCollapsePattern)
        if pattern:
            guard()
            if pattern.ExpandCollapseState == 0:
                pattern.Expand()
        else:
            _activate(desktop, menu, guard)


def _perform_control(desktop, request, root, origin, *, background_guard=None):
    def guard():
        if background_guard:
            background_guard()
        else:
            _check_root(desktop, root, origin)

    scoped = bool(request.panel or request.tab)
    if background_guard and request.tab:
        raise DesktopError("Open the requested tab in the foreground first.")
    tab_selected = _open_tab(desktop, root, origin, request) if request.tab else None

    @_refreshable
    def locate():
        guard()
        return _find(desktop, root, request)

    control = locate()
    if (
        not control and not scoped and not background_guard
        and request.operation in {"open the", "switch to", "select", "choose", "go to"}
        and not UNSAFE.search(request.label)
    ):
        _reveal_navigation(desktop, root, guard)
    if not control:
        navigation = (
            not scoped and not background_guard and request.operation in {
                "open the", "switch to", "select", "choose", "enable", "turn on",
                "disable", "turn off", "switch off", "switch on",
                "fill",
            } and not UNSAFE.search(request.label)
        )
        failure = MissingNavigationTarget(root, origin) if navigation else (
            "No unique matching control is visible."
        )
        control = desktop.wait(locate, failure, 2 if navigation else 3)
    auto = desktop.auto
    op = request.operation

    def check():
        guard()
        if tab_selected and not tab_selected():
            raise DesktopError("The selected tab changed. Stopped.")
        if request.panel or request.tab:
            current = _find(desktop, root, request)
            if current is None or not auto.ControlsAreSame(current, control):
                raise DesktopError("The panel changed. Stopped.")
            guard()
        if (
            not control.IsEnabled
            or control.IsOffscreen
            or not _matches(control, request)
        ):
            raise DesktopError("The application or control changed. Stopped.")

    check()
    if background_guard:
        if op in {"select", "choose", "pick"}:
            pattern = control.GetPattern(auto.PatternId.SelectionItemPattern)
            if not pattern:
                raise DesktopError("This control requires foreground interaction.")
            if not pattern.IsSelected:
                check()
                pattern.Select()
                desktop.wait(lambda: pattern.IsSelected, "Selection unconfirmed.")
            return "Item selected"
        if op not in {*_DIRECTIONS, "toggle", "expand", "collapse", "fill"}:
            raise DesktopError("This action requires foreground interaction.")
    if op == "open_result":
        before = desktop.frame()
        if control.ControlTypeName != "HyperlinkControl" and not control.GetPattern(
            auto.PatternId.InvokePattern
        ):
            raise DesktopError("The item is visible but has no verified Open action.")
        _activate(desktop, control, check)
        desktop.wait_for_change(before, "Couldn’t verify the result opened.")
        return "Opened the matching result"
    if op in {"fill", "search"}:
        if control.IsPassword or (op == "fill" and SENSITIVE.search(_label(control))):
            raise DesktopError("Password and sensitive fields require manual entry.")
        value = control.GetPattern(auto.PatternId.ValuePattern)
        if not value or value.IsReadOnly or value.Value:
            raise DesktopError("Use an empty, editable text field.")
        check()
        value.SetValue(request.value)
        desktop.wait(
            lambda: value.Value == request.value, "Check the field before retrying."
        )
        guard()
        if op == "search":
            check()
            button = _find(
                desktop, root, replace(request, operation="click", label="Search", value="")
            )
            before = desktop.frame()
            if button and button.ControlTypeName == "ButtonControl":
                if value.Value != request.value:
                    raise DesktopError("Couldn’t confirm the search button.")
                _activate(desktop, button, check)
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
                lambda: expand.ExpandCollapseState == expected,
                "Menu state unconfirmed.",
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
    choices = memory.preferred(key, methods)
    if op in {"open the", "switch to", "select", "choose", "pick"}:
        choices = ["select", "invoke"]
    for method in choices:
        pattern_id, action, result = methods[method]
        pattern = control.GetPattern(pattern_id)
        if pattern:
            if method == "select" and pattern.IsSelected:
                return "Item already selected"
            before = desktop.frame() if method == "invoke" else None
            previous = pattern.ToggleState if method == "toggle" else None
            check()
            if getattr(pattern, action)() is False:
                raise DesktopError("Control action failed. Check the application.")
            if method == "invoke":
                desktop.wait_for_change(
                    before, "Control invoked but no visible result."
                )
            elif method == "select":
                @_refreshable
                def selected():
                    guard()
                    return pattern.IsSelected

                def confirmed():
                    if selected():
                        return True
                    # WinUI can destroy the menu item as soon as its page opens.
                    if request.app.casefold() in APPS["calculator"]:
                        return any(
                            node.ControlTypeName == "TextControl"
                            and node.AutomationId == "Header"
                            and _name(node.Name) == _name(request.label).removesuffix(" mode")
                            + " calculator mode"
                            for node in _scan(root, check=guard)
                        )
                    return False

                desktop.wait(confirmed, "Selection unconfirmed.")
            else:
                desktop.wait(
                    lambda: pattern.ToggleState != previous, "Switch unchanged."
                )
            memory.remember(key, method)
            return result
    before = desktop.frame()
    _pointer_click(desktop, control, check)
    desktop.wait_for_change(before, "Clicked the control but no visible result.")
    return "Control clicked"
