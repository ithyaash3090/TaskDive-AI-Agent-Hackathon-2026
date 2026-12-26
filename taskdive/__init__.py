"""TaskDive — Zero-Egress Hybrid Desktop Agent."""

from taskdive.bus import InMemoryEventBus
from taskdive.config import TaskDiveConfig, VLMConfig, recommend_vlm_preset
from taskdive.schemas import (
    AgentState,
    BlockerClass,
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    GroundSource,
    PlannedStep,
    RiskTier,
    UIElementNode,
)

__version__ = "0.1.0"

__all__ = [
    "AgentState",
    "BlockerClass",
    "BoundingBox",
    "EventTopic",
    "ExecutionEvent",
    "GroundSource",
    "InMemoryEventBus",
    "PlannedStep",
    "RiskTier",
    "TaskDiveConfig",
    "UIElementNode",
    "VLMConfig",
    "__version__",
    "recommend_vlm_preset",
]
