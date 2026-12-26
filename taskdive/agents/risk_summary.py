"""Risk-tier annotations and plain-language HITL summaries for PlannedSteps."""

from __future__ import annotations

import re
import unicodedata
from uuid import uuid4

from pydantic import BaseModel

from taskdive.enclave.enclave import PIIEnclave
from taskdive.schemas import (
    EventTopic,
    ExecutionEvent,
    PlannedStep,
    RiskTier,
)

MAX_ACTION_CHARS = 48
MAX_TARGET_CHARS = 90
MAX_PAYLOAD_CHARS = 500

_TOKEN_PATTERN = re.compile(r"\[[A-Z][A-Z0-9_]*\]")

RISK_LABELS: dict[RiskTier, str] = {
    RiskTier.SAFE_READ: "Read only",
    RiskTier.REVERSIBLE_UI: "Reversible",
    RiskTier.EXTERNAL_COMMIT: "Approval required",
}


class StepAnnotation(BaseModel):
    """Sanitized risk-tier metadata and plain-language summary for HITL UI."""

    step_id: str
    risk_tier: RiskTier | None = None
    risk_label: str
    action_label: str
    target_label: str
    payload_preview: str | None = None
    plain_summary: str
    approval_required: bool
    hitl_valid: bool
    validation_error: str | None = None


def _strip_control_chars(text: str, *, allow_newlines: bool) -> str:
    """Remove invisible/control characters while optionally collapsing newlines."""
    cleaned_chars: list[str] = []
    for ch in text:
        cat = unicodedata.category(ch)
        if ch == "\n":
            cleaned_chars.append("\n" if allow_newlines else " ")
        elif cat in {"Cc", "Cf", "Cs"}:
            cleaned_chars.append(" ")
        else:
            cleaned_chars.append(ch)
    out = "".join(cleaned_chars)
    if not allow_newlines:
        out = re.sub(r"\s+", " ", out)
    return out.strip()


def _preserve_only_valid_tokens(text: str) -> str:
    """Replace stray brackets outside valid [TOKEN] placeholders."""
    tokens: list[str] = []

    def _stash(match: re.Match[str]) -> str:
        tokens.append(match.group(0))
        return f"\x00T{len(tokens) - 1}\x00"

    stashed = _TOKEN_PATTERN.sub(_stash, text)
    stashed = stashed.replace("[", "(").replace("]", ")")
    for idx, tok in enumerate(tokens):
        stashed = stashed.replace(f"\x00T{idx}\x00", tok)
    return stashed


def _truncate(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    if limit <= 3:
        return text[:limit]
    return f"{text[: limit - 3].rstrip()}..."


def sanitize_step_for_hitl(
    step: PlannedStep,
    enclave: PIIEnclave | None = None,
) -> PlannedStep:
    """Return a copy of step normalized and sanitized for safe HITL inspection."""
    sanitizer = enclave or PIIEnclave()
    safe_action = _strip_control_chars(
        sanitizer.sanitize_text(step.action_type or "action"),
        allow_newlines=False,
    )
    safe_action = _truncate(safe_action or "action", MAX_ACTION_CHARS)

    safe_target = step.target
    if safe_target is not None:
        raw_name = safe_target.name or safe_target.element_id
        safe_name = _strip_control_chars(
            sanitizer.sanitize_text(raw_name),
            allow_newlines=False,
        )
        safe_name = _truncate(safe_name or safe_target.element_id, MAX_TARGET_CHARS)
        safe_win = _strip_control_chars(
            sanitizer.sanitize_text(safe_target.window_title),
            allow_newlines=False,
        )
        safe_target = safe_target.model_copy(
            update={"name": safe_name, "window_title": safe_win}
        )

    safe_payload = step.sanitized_payload
    if safe_payload is not None:
        cleaned_payload = _strip_control_chars(
            sanitizer.sanitize_text(safe_payload),
            allow_newlines=True,
        )
        cleaned_payload = _preserve_only_valid_tokens(cleaned_payload)
        safe_payload = (
            _truncate(cleaned_payload, MAX_PAYLOAD_CHARS)
            if cleaned_payload
            else None
        )

    safe_intent = _strip_control_chars(
        sanitizer.sanitize_text(step.intent),
        allow_newlines=False,
    )
    safe_rationale = _strip_control_chars(
        sanitizer.sanitize_text(step.rationale),
        allow_newlines=False,
    )

    return step.model_copy(
        update={
            "intent": safe_intent or step.intent,
            "action_type": safe_action,
            "target": safe_target,
            "sanitized_payload": safe_payload,
            "rationale": safe_rationale,
        }
    )


def annotate_step(
    step: PlannedStep,
    enclave: PIIEnclave | None = None,
) -> StepAnnotation:
    """Produce risk-tier annotation and plain-language summary for a PlannedStep."""
    safe_step = sanitize_step_for_hitl(step, enclave=enclave)
    readiness = safe_step.readiness_error()

    risk = safe_step.risk_tier
    risk_label = RISK_LABELS.get(risk, "Stopped") if risk is not None else "Stopped"
    action_label = safe_step.action_type.replace("_", " ").strip() or "action"
    target_label = (
        safe_step.target.name.strip() if safe_step.target is not None else "Missing target"
    )
    win_suffix = (
        f" in {safe_step.target.window_title}"
        if safe_step.target is not None and safe_step.target.window_title
        else ""
    )

    payload_part = (
        f" with '{safe_step.sanitized_payload}'"
        if safe_step.sanitized_payload
        else ""
    )
    summary = (
        f"{action_label.capitalize()} '{target_label}'{win_suffix}"
        f"{payload_part} [{risk_label}]"
    )
    if safe_step.rationale:
        summary = f"{summary} — {safe_step.rationale}"

    return StepAnnotation(
        step_id=safe_step.step_id,
        risk_tier=risk,
        risk_label=risk_label,
        action_label=action_label,
        target_label=target_label,
        payload_preview=safe_step.sanitized_payload,
        plain_summary=summary,
        approval_required=risk == RiskTier.EXTERNAL_COMMIT,
        hitl_valid=readiness is None,
        validation_error=readiness,
    )


def build_approval_event(
    step: PlannedStep,
    run_id: str,
    request_id: str | None = None,
    enclave: PIIEnclave | None = None,
) -> ExecutionEvent:
    """Build a sanitized APPROVAL_REQUESTED event ready for the HITL Approval Pill."""
    safe_step = sanitize_step_for_hitl(step, enclave=enclave)
    err = safe_step.readiness_error()
    if err is not None:
        raise ValueError(f"Cannot request HITL approval for unready step: {err}")
    if safe_step.risk_tier != RiskTier.EXTERNAL_COMMIT:
        raise ValueError(
            "APPROVAL_REQUESTED is reserved for EXTERNAL_COMMIT steps."
        )

    annotation = annotate_step(safe_step, enclave=enclave)
    req_id = request_id or uuid4().hex
    return ExecutionEvent(
        topic=EventTopic.APPROVAL_REQUESTED,
        run_id=run_id,
        source_agent="planner",
        payload={
            "request_id": req_id,
            "step_id": safe_step.step_id,
            "step": safe_step.model_dump(mode="json"),
            "risk_label": annotation.risk_label,
            "plain_summary": annotation.plain_summary,
        },
    )
