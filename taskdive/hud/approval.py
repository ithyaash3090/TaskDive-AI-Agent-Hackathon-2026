"""A single review of a specific, already-sanitized external action."""

import re
import unicodedata
from dataclasses import dataclass

from taskdive import ExecutionEvent, PlannedStep, RiskTier
from taskdive.enclave import PIIPatternDetector

TOKEN = re.compile(r"\[[A-Z][A-Z0-9_]*\]")
DETECTOR = PIIPatternDetector()
MAX_PAYLOAD = 500


def check_text(text: str, limit: int) -> bool:
    return (
        bool(text.strip())
        and len(text) <= limit
        and not any(
            unicodedata.category(c) in {"Cc", "Cf", "Cs"} and c != "\n" for c in text
        )
        and not DETECTOR.detect_in_text(text)
    )


def edit_error(original: str, proposed: str) -> str:
    if not check_text(proposed, MAX_PAYLOAD):
        return "Use masked text only, between 1 and 500 characters."
    remainder = TOKEN.sub("", proposed)
    if (
        "[" in remainder
        or "]" in remainder
        or TOKEN.findall(original) != TOKEN.findall(proposed)
    ):
        return "Keep all original tokens in the same order."
    return ""


@dataclass(frozen=True)
class Review:
    request_id: str
    step: PlannedStep
    action: str
    destination: str

    @property
    def payload(self) -> str:
        return self.step.sanitized_payload or ""

    @classmethod
    def read(cls, event: ExecutionEvent):
        data = event.payload
        request_id = data.get("request_id", event.event_id)
        value = data.get("step", data)
        if isinstance(value, PlannedStep):
            value = value.model_dump()
        # Don't let PlannedStep generate an unrelated ID for an incomplete request.
        if not isinstance(value, dict) or not value.get("step_id"):
            raise ValueError("Missing approval step")
        step = PlannedStep.model_validate(value).model_copy(deep=True)
        if (
            not isinstance(request_id, str)
            or not request_id.strip()
            or step.risk_tier != RiskTier.EXTERNAL_COMMIT
            or step.readiness_error()
            or data.get("step_id", step.step_id) != step.step_id
        ):
            raise ValueError("Unbound review")
        target = step.target
        action = step.action_type.replace("_", " ").strip()
        destination = target.name.strip()
        if (
            not check_text(action, 48)
            or not check_text(destination, 90)
            or "\n" in action + destination
        ):
            raise ValueError("Missing or unsafe action summary")
        payload = step.sanitized_payload
        if payload is not None and edit_error(payload, payload):
            raise ValueError("Missing or unsafe payload")
        return cls(request_id, step, action, destination)
