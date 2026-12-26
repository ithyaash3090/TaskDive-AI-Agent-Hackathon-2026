"""Tier-1 Windows UIA Tree Builder and Win32/DWM window geometry helpers."""

from __future__ import annotations

import ctypes
import sys
import time
from collections import Counter, deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

from rapidfuzz import fuzz

from taskdive.enclave.capture import enable_dpi_awareness, get_dpi_scale
from taskdive.schemas import BoundingBox, GroundSource, UIElementNode


@dataclass(slots=True)
class WindowGeometry:
    """Physical screen geometry and DPI metadata for a top-level window."""

    hwnd: int
    title: str
    class_name: str
    bounds: BoundingBox
    dpi_scale: float = 1.0
    is_active: bool = False


@dataclass(slots=True)
class UIATreeSnapshot:
    """Deterministic Tier-1 UIA control snapshot for a target window."""

    window: WindowGeometry
    nodes: list[UIElementNode]
    build_time_ms: float

    @property
    def control_count(self) -> int:
        return len(self.nodes)


class UIAControlLike(Protocol):
    """Minimal protocol satisfied by uiautomation controls and mock tree nodes."""

    Name: str
    ControlTypeName: str
    AutomationId: str
    BoundingRectangle: Any

    def GetChildren(self) -> list[Any]: ...


def compute_relative_offset(
    node_bounds: BoundingBox,
    window_bounds: BoundingBox,
) -> tuple[float, float]:
    """Compute normalized [0.0, 1.0] center offset of node_bounds inside window_bounds."""
    cx, cy = node_bounds.center
    rx = (cx - window_bounds.x) / float(window_bounds.width)
    ry = (cy - window_bounds.y) / float(window_bounds.height)
    return (
        round(max(0.0, min(1.0, rx)), 6),
        round(max(0.0, min(1.0, ry)), 6),
    )


def resolve_bounds_from_relative_offset(
    relative_offset: tuple[float, float],
    window_bounds: BoundingBox,
    width: int = 24,
    height: int = 24,
) -> BoundingBox:
    """Reconstruct screen-space BoundingBox from a window-relative offset."""
    rx, ry = relative_offset
    cx = window_bounds.x + int(round(rx * window_bounds.width))
    cy = window_bounds.y + int(round(ry * window_bounds.height))
    x = max(0, cx - width // 2)
    y = max(0, cy - height // 2)
    return BoundingBox(x=x, y=y, width=max(1, width), height=max(1, height))


def get_window_geometry(hwnd: int, is_active: bool = False) -> WindowGeometry | None:
    """Query Win32/DWM shadow-free bounds and title for a window handle."""
    if sys.platform != "win32" or hwnd <= 0:
        return None

    enable_dpi_awareness()
    try:
        user32 = ctypes.windll.user32
        dwmapi = ctypes.windll.dwmapi

        class _Rect(ctypes.Structure):
            _fields_ = [
                ("left", ctypes.c_long),
                ("top", ctypes.c_long),
                ("right", ctypes.c_long),
                ("bottom", ctypes.c_long),
            ]

        rect = _Rect()
        # DWMWA_EXTENDED_FRAME_BOUNDS = 9
        hr = dwmapi.DwmGetWindowAttribute(
            ctypes.c_void_p(hwnd),
            9,
            ctypes.byref(rect),
            ctypes.sizeof(rect),
        )
        if hr != 0 and not user32.GetWindowRect(
            ctypes.c_void_p(hwnd), ctypes.byref(rect)
        ):
            return None

        width = rect.right - rect.left
        height = rect.bottom - rect.top
        if width <= 0 or height <= 0:
            return None

        length = user32.GetWindowTextLengthW(ctypes.c_void_p(hwnd))
        title_buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(ctypes.c_void_p(hwnd), title_buf, length + 1)

        cls_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(ctypes.c_void_p(hwnd), cls_buf, 256)

        bounds = BoundingBox(
            x=max(0, int(rect.left)),
            y=max(0, int(rect.top)),
            width=int(width),
            height=int(height),
        )
        dpi_scale = get_dpi_scale({"left": bounds.x, "top": bounds.y})
        return WindowGeometry(
            hwnd=hwnd,
            title=title_buf.value,
            class_name=cls_buf.value,
            bounds=bounds,
            dpi_scale=dpi_scale,
            is_active=is_active,
        )
    except Exception:
        return None


def get_foreground_window_geometry() -> WindowGeometry | None:
    """Return WindowGeometry for the current Win32 foreground window."""
    if sys.platform != "win32":
        return None
    try:
        hwnd = int(ctypes.windll.user32.GetForegroundWindow())
    except Exception:
        return None
    return get_window_geometry(hwnd, is_active=True)


def _extract_rect(raw_rect: Any) -> BoundingBox | None:
    """Convert a UIA BoundingRectangle (object or 4-tuple) into a BoundingBox."""
    if raw_rect is None:
        return None
    if isinstance(raw_rect, BoundingBox):
        return raw_rect
    if isinstance(raw_rect, (tuple, list)) and len(raw_rect) == 4:
        left, top, right, bottom = (int(v) for v in raw_rect)
    elif hasattr(raw_rect, "left") and hasattr(raw_rect, "right"):
        left = int(raw_rect.left)
        top = int(raw_rect.top)
        right = int(raw_rect.right)
        bottom = int(raw_rect.bottom)
    else:
        return None

    width = right - left
    height = bottom - top
    if width <= 0 or height <= 0:
        return None
    return BoundingBox(
        x=max(0, left),
        y=max(0, top),
        width=width,
        height=height,
    )


PANEL_TYPES = frozenset({
    "PaneControl", "GroupControl", "WindowControl", "ToolBarControl",
    "TabControl", "TabItemControl", "MenuControl", "MenuBarControl",
    "TreeControl", "TreeItemControl", "ListControl", "ListItemControl",
    "DocumentControl", "DataGridControl", "DataItemControl", "TableControl",
    "CustomControl", "SplitButtonControl", "AppBarControl",
})


class UIATreeBuilder:
    """Fast Tier-1 Windows UIA accessibility tree builder and control matcher."""

    def __init__(
        self,
        root_provider: Callable[[int | None], tuple[WindowGeometry, Any]] | None = None,
        max_depth: int = 18,
        max_nodes: int = 400,
    ) -> None:
        self._root_provider = root_provider
        self.max_depth = max(1, max_depth)
        self.max_nodes = max(1, max_nodes)

    def _default_root(self, hwnd: int | None) -> tuple[WindowGeometry, Any]:
        if sys.platform != "win32":
            raise RuntimeError(
                "Native Windows UIA requires win32 or a mock root_provider."
            )
        import uiautomation as auto

        if hwnd is not None:
            ctrl = auto.ControlFromHandle(hwnd)
            geom = get_window_geometry(hwnd, is_active=False)
        else:
            ctrl = auto.GetForegroundControl()
            geom = get_foreground_window_geometry()

        if geom is None:
            rect = _extract_rect(
                getattr(ctrl, "BoundingRectangle", None)
            ) or BoundingBox(x=0, y=0, width=1920, height=1080)
            geom = WindowGeometry(
                hwnd=int(getattr(ctrl, "NativeWindowHandle", 0) or 0),
                title=str(getattr(ctrl, "Name", "") or ""),
                class_name=str(getattr(ctrl, "ClassName", "") or ""),
                bounds=rect,
                dpi_scale=get_dpi_scale({"left": rect.x, "top": rect.y}),
                is_active=True,
            )
        return geom, ctrl

    def build_snapshot(self, hwnd: int | None = None) -> UIATreeSnapshot:
        """Walk the target window UIA tree (bounded) and return a UIATreeSnapshot."""
        start = time.perf_counter()
        provider = self._root_provider or self._default_root
        window, root_ctrl = provider(hwnd)

        nodes: list[UIElementNode] = []
        queue = deque([(root_ctrl, 0, ())])
        visited = 0

        while queue and len(nodes) < self.max_nodes and visited < self.max_nodes * 4:
            ctrl, depth, parents = queue.popleft()
            visited += 1
            if getattr(ctrl, "IsOffscreen", False) or getattr(ctrl, "IsPassword", False):
                continue
            name = str(getattr(ctrl, "Name", "") or "").strip()
            control_type = str(getattr(ctrl, "ControlTypeName", "") or "Unknown")
            bounds = _extract_rect(getattr(ctrl, "BoundingRectangle", None))
            if bounds is not None:
                automation_id = str(getattr(ctrl, "AutomationId", "") or "").strip()
                is_enabled = bool(getattr(ctrl, "IsEnabled", True))

                element_id = automation_id or f"uia-{len(nodes)}"
                props: dict[str, Any] = {"is_enabled": is_enabled, "depth": depth}
                if window.hwnd:
                    props["window_handle"] = window.hwnd
                if parents:
                    props["panel"] = " > ".join(parents)
                if automation_id:
                    props["automation_id"] = automation_id
                value = getattr(ctrl, "Value", None)
                if value is not None:
                    props["value"] = str(value)

                nodes.append(
                    UIElementNode(
                        element_id=element_id,
                        name=name,
                        control_type=control_type,
                        bounds=bounds,
                        source=GroundSource.UIA_FAST_PATH,
                        confidence=1.0,
                        relative_offset=compute_relative_offset(bounds, window.bounds),
                        window_title=window.title,
                        properties=props,
                    )
                )

            if depth < self.max_depth:
                if depth and name and control_type in PANEL_TYPES:
                    parents = (*parents[-2:], name)
                get_children = getattr(ctrl, "GetChildren", None)
                if callable(get_children):
                    for child in get_children() or ():
                        queue.append((child, depth + 1, parents))

        # Automation IDs can repeat across panels. Reserve every original ID
        # and issue distinct references for all members of a duplicate group.
        ids = Counter(node.element_id.casefold() for node in nodes)
        for index, node in enumerate(nodes):
            if ids[node.element_id.casefold()] > 1:
                reference = f"uia-row-{index}"
                while reference in ids:
                    reference += "-"
                node.element_id = reference

        elapsed_ms = (time.perf_counter() - start) * 1000.0
        return UIATreeSnapshot(
            window=window,
            nodes=nodes,
            build_time_ms=round(elapsed_ms, 3),
        )

    def find_controls(
        self,
        snapshot: UIATreeSnapshot,
        query: str,
        control_type: str | None = None,
        min_score: float = 0.55,
    ) -> list[UIElementNode]:
        """Rank UIA nodes matching query (name / automation_id) and optional control_type."""
        q = query.strip().lower()
        if not q:
            return []

        want_type = control_type.strip().lower() if control_type else None
        scored: list[tuple[float, UIElementNode]] = []

        for node in snapshot.nodes:
            if node.properties.get("is_enabled") is False:
                continue
            if want_type and want_type not in node.control_type.lower():
                continue

            name_l = node.name.lower()
            aid_l = str(node.properties.get("automation_id", "")).lower()
            candidates = [text for text in (name_l, aid_l) if text]
            if not candidates:
                continue

            best = 0.0
            for text in candidates:
                if text == q:
                    best = max(best, 1.0)
                elif q in text:
                    best = max(best, 0.88)
                else:
                    best = max(best, fuzz.token_set_ratio(q, text) / 100.0 * 0.85)

            if best >= min_score:
                scored.append(
                    (best, node.model_copy(update={"confidence": round(best, 4)}))
                )

        scored.sort(key=lambda item: item[0], reverse=True)
        return [node for _, node in scored]
