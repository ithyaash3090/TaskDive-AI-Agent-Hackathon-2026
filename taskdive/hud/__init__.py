"""Spotlight HUD, AR target overlay, HITL Approval Pill, and Live runner."""

from __future__ import annotations

from typing import Any

__all__ = [
    "LiveHudRunner",
    "local_models_available",
    "prewarm_ocr_adapter",
    "probe_local_vlm",
    "resolve_hud_vlm_config",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from taskdive.hud import live

        return getattr(live, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
