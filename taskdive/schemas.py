"""Typed domain schemas and event contracts shared across TaskDive agents."""

from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field


class RiskTier(StrEnum):
    """Policy risk classification levels aligned with HITL safety gates."""

    SAFE_READ = "SAFE_READ"
    REVERSIBLE_UI = "REVERSIBLE_UI"
    EXTERNAL_COMMIT = "EXTERNAL_COMMIT"


class GroundSource(StrEnum):
    """Mechanism used to resolve a target UI element."""

    UIA_FAST_PATH = "UIA_FAST_PATH"
    VLM_ROI_CROP = "VLM_ROI_CROP"
    EPISODIC_CACHE = "EPISODIC_CACHE"


class BlockerClass(StrEnum):
    """Standard runtime blocker categories handled by Episodic Recovery."""

    MODAL_POPUP = "MODAL_POPUP"
    SPINNER_WAIT = "SPINNER_WAIT"
    FOCUS_LOSS = "FOCUS_LOSS"
    LAYOUT_SHIFT = "LAYOUT_SHIFT"
    UNKNOWN = "UNKNOWN"


class AgentState(StrEnum):
    """Lifecycle states emitted to the Spotlight HUD and Audit Studio."""

    IDLE = "IDLE"
    CAPTURING = "CAPTURING"
    GROUNDING = "GROUNDING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    EXECUTING = "EXECUTING"
    VERIFYING = "VERIFYING"
    RECOVERING = "RECOVERING"
    INTERRUPTED = "INTERRUPTED"
    FAILED = "FAILED"
    COMPLETED = "COMPLETED"


class EventTopic(StrEnum):
    """Typed pub/sub topics carried on the in-memory event bus."""

    COMMAND_SUBMITTED = "command.submitted"
    FRAME_MASKED = "enclave.frame_masked"
    TARGET_GROUNDED = "graph.target_grounded"
    PLAN_COMPILED = "planner.plan_compiled"
    APPROVAL_REQUESTED = "guard.approval_requested"
    APPROVAL_DECIDED = "guard.approval_decided"
    ACTION_EXECUTED = "executor.action_executed"
    STATE_VERIFIED = "verifier.state_verified"
    BLOCKER_DETECTED = "verifier.blocker_detected"
    RECOVERY_APPLIED = "recovery.applied"
    EGRESS_ALERT = "guard.egress_alert"
    TRACE_RECORDED = "sandbox.trace_recorded"
    AGENT_STATE_CHANGED = "agent.state_changed"


class BoundingBox(BaseModel):
    """Screen-space or crop-space rectangle with non-zero dimensions."""

    x: int = Field(ge=0)
    y: int = Field(ge=0)
    width: int = Field(gt=0)
    height: int = Field(gt=0)

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)

    @property
    def area(self) -> int:
        return self.width * self.height

    def as_tuple(self) -> tuple[int, int, int, int]:
        return (self.x, self.y, self.width, self.height)


class UIElementNode(BaseModel):
    """Grounded UI control combining semantic and visual anchor metadata."""

    element_id: str = Field(min_length=1)
    name: str = ""
    control_type: str = "Unknown"
    bounds: BoundingBox
    source: GroundSource
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    relative_offset: tuple[float, float] | None = None
    window_title: str = ""
    properties: dict[str, Any] = Field(default_factory=dict)


class PIISpan(BaseModel):
    """Single masked PII occurrence mapped to an ephemeral token."""

    token: str = Field(pattern=r"^\[[A-Z0-9_]+]$")
    category: str = Field(min_length=1)
    bounds: BoundingBox
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)


class MaskedFrame(BaseModel):
    """Captured frame metadata after offline PII masking."""

    frame_id: str = Field(default_factory=lambda: uuid4().hex)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    dpi_scale: float = Field(default=1.0, gt=0.0)
    spans: list[PIISpan] = Field(default_factory=list)
    has_raw_in_vault: bool = True


class PlannedStep(BaseModel):
    """Executable UI action with mandatory target and policy risk metadata."""

    step_id: str = Field(default_factory=lambda: uuid4().hex[:12])
    intent: str = Field(min_length=1)
    action_type: str = Field(min_length=1)
    target: UIElementNode | None = None
    sanitized_payload: str | None = None
    risk_tier: RiskTier | None = None
    rationale: str = ""

    def readiness_error(self) -> str | None:
        """Return a reason if target or risk metadata is missing, else None."""
        if self.risk_tier is None:
            return "Missing risk classification; stopping for policy safety."
        if self.target is None:
            return "Missing grounded target control; stopping execution."
        return None


class ApprovalDecision(BaseModel):
    """Operator HITL response from the Approval Pill HUD."""

    step_id: str = Field(min_length=1)
    approved: bool
    edited_payload: str | None = None
    reason: str | None = None
    requires_reapproval: bool = False


class VerificationOutcome(BaseModel):
    """ROI-Scoped SSIM and UIA delta outcome produced after step execution."""

    step_id: str = Field(min_length=1)
    passed: bool
    roi_ssim: float = Field(ge=-1.0, le=1.0)
    uia_delta: dict[str, Any] = Field(default_factory=dict)
    blocker: BlockerClass | None = None
    detail: str = ""


class ExecutionEvent(BaseModel):
    """Envelope published across the TaskDive in-memory event bus."""

    event_id: str = Field(default_factory=lambda: uuid4().hex)
    topic: EventTopic
    timestamp_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))
    run_id: str = Field(min_length=1)
    source_agent: str = Field(min_length=1)
    payload: dict[str, Any] = Field(default_factory=dict)
