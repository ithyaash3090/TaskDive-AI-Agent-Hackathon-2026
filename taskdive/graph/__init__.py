"""Hybrid UIA-first + cropped local VLM grounding graph."""

from taskdive.graph.prompts import (
    PromptBundle,
    build_grounding_prompt,
    build_planning_prompt,
    build_recovery_prompt,
)
from taskdive.graph.roi_grid import (
    ROICropSpec,
    compute_roi_crop_box,
    encode_roi_with_grid,
    grid_cell_to_normalized_center,
    normalized_box_to_screen,
    normalized_to_screen_point,
)
from taskdive.graph.vlm_client import (
    HealthStatus,
    LlamaServerClient,
    LlamaServerRunner,
    VLMClientError,
    VLMCompletionResult,
    VLMOutputParseError,
    VLMTimeoutError,
    VLMUnavailableError,
    extract_json_payload,
)

__all__ = [
    "HealthStatus",
    "LlamaServerClient",
    "LlamaServerRunner",
    "PromptBundle",
    "ROICropSpec",
    "VLMClientError",
    "VLMCompletionResult",
    "VLMOutputParseError",
    "VLMTimeoutError",
    "VLMUnavailableError",
    "build_grounding_prompt",
    "build_planning_prompt",
    "build_recovery_prompt",
    "compute_roi_crop_box",
    "encode_roi_with_grid",
    "extract_json_payload",
    "grid_cell_to_normalized_center",
    "normalized_box_to_screen",
    "normalized_to_screen_point",
]
