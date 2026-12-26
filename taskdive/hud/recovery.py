"""Run-scoped presentation of the worker's blocker and verification events."""

from dataclasses import dataclass, replace

from taskdive import EventTopic
from taskdive.schemas import BlockerClass

BLOCKER_LABELS = {
    BlockerClass.MODAL_POPUP: "Blocking dialog",
    BlockerClass.SPINNER_WAIT: "Application still loading",
    BlockerClass.FOCUS_LOSS: "Window lost focus",
    BlockerClass.LAYOUT_SHIFT: "Control moved",
    BlockerClass.UNKNOWN: "Blocked step",
}


@dataclass(frozen=True)
class RecoveryFeedback:
    step_id: str | None
    blocker: BlockerClass
    attempt: int | None
    max_attempts: int | None
    cached: bool
    phase: str = "healing"

    @classmethod
    def detected(cls, step_id, payload):
        try:
            blocker = BlockerClass(payload.get("blocker"))
        except ValueError:
            blocker = BlockerClass.UNKNOWN
        attempt = positive_integer(payload.get("attempt"))
        limit = positive_integer(payload.get("max_attempts"))
        return cls(
            step_id,
            blocker,
            attempt,
            limit if attempt and limit and limit >= attempt else None,
            payload.get("cached") is True,
        )

    def advance(self, topic, step_id, payload):
        if step_id != self.step_id:
            return self
        attempt = positive_integer(payload.get("attempt"))
        if attempt != self.attempt:
            return self
        if topic == EventTopic.RECOVERY_APPLIED and self.phase == "healing":
            return replace(self, phase="checking")
        if topic == EventTopic.STATE_VERIFIED and self.phase == "checking":
            passed = payload.get("passed")
            if type(passed) is bool:
                return replace(self, phase="restored" if passed else "retry")
        return self

    def detail(self):
        parts = [BLOCKER_LABELS[self.blocker]]
        if self.attempt:
            count = f"Attempt {self.attempt}"
            if self.max_attempts:
                count += f" of {self.max_attempts}"
            parts.append(count)
        if self.cached:
            parts.append("Cached recovery")
        return "  ·  ".join(parts)


def positive_integer(value):
    return value if type(value) is int and value > 0 else None
