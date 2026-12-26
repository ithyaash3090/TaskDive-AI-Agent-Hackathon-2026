"""Hybrid UIA-first + cropped local VLM grounding graph."""

from taskdive.graph.anchor_fusion import (
    AnchorFusionEngine,
    AnchorRegistry,
    CrossModalAnchor,
    bounding_box_iou,
    box_contains_center,
)
from taskdive.graph.hybrid_router import (
    GroundingResult,
    HybridGroundingRouter,
    LlamaVLMGrounder,
    VLMGrounderFn,
)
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
from taskdive.graph.uia_tree import (
    UIATreeBuilder,
    UIATreeSnapshot,
    WindowGeometry,
    compute_relative_offset,
    get_foreground_window_geometry,
    get_window_geometry,
    resolve_bounds_from_relative_offset,
)
from taskdive.graph.vision_grounder import (
    CroppedVisionGrounder,
    VisionGroundingOutcome,
    VLMGroundResponse,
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
    "AnchorFusionEngine",
    "AnchorRegistry",
    "CrossModalAnchor",
    "CroppedVisionGrounder",
    "GroundingResult",
    "HealthStatus",
    "HybridGroundingRouter",
    "LlamaServerClient",
    "LlamaServerRunner",
    "LlamaVLMGrounder",
    "PromptBundle",
    "ROICropSpec",
    "UIATreeBuilder",
    "UIATreeSnapshot",
    "VLMClientError",
    "VLMCompletionResult",
    "VLMGroundResponse",
    "VLMGrounderFn",
    "VLMOutputParseError",
    "VLMTimeoutError",
    "VLMUnavailableError",
    "VisionGroundingOutcome",
    "WindowGeometry",
    "bounding_box_iou",
    "box_contains_center",
    "build_grounding_prompt",
    "build_planning_prompt",
    "build_recovery_prompt",
    "compute_relative_offset",
    "compute_roi_crop_box",
    "encode_roi_with_grid",
    "extract_json_payload",
    "get_foreground_window_geometry",
    "get_window_geometry",
    "grid_cell_to_normalized_center",
    "normalized_box_to_screen",
    "normalized_to_screen_point",
    "resolve_bounds_from_relative_offset",
]
