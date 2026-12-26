"""Unit tests for PolicyGate, ZeroEgressMonitor, and OSKinematicsExecutor."""

from __future__ import annotations

import socket

import pytest

from taskdive.agents.executor import OSKinematicsExecutor
from taskdive.bus import InMemoryEventBus
from taskdive.config import GuardConfig
from taskdive.enclave.vault import EphemeralTokenVault
from taskdive.guard.egress import (
    ZeroEgressMonitor,
    ZeroEgressViolationError,
    is_loopback_address,
)
from taskdive.guard.policy import ActionRiskClassifier, PolicyGate
from taskdive.guard.desktop import DesktopCommandGate
from taskdive.schemas import (
    ApprovalDecision,
    BoundingBox,
    EventTopic,
    GroundSource,
    PlannedStep,
    RiskTier,
    UIElementNode,
)


class _StubOSBackend:
    """Headless OS input recorder verifying pointer moves and keystrokes."""

    def __init__(self) -> None:
        self.events: list[tuple[str, object]] = []

    def focus_window(self, hwnd: int | None = None, window_title: str = "") -> bool:
        self.events.append(("focus_window", (hwnd, window_title)))
        return True

    def move_to(self, x: int, y: int, duration: float = 0.12) -> None:
        self.events.append(("move_to", (x, y, duration)))

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.events.append(("click", (x, y, button, clicks)))

    def write_text(self, text: str, interval: float = 0.01) -> None:
        self.events.append(("write_text", text))

    def press_key(self, key: str) -> None:
        self.events.append(("press_key", key))

    def hotkey(self, *keys: str) -> None:
        self.events.append(("hotkey", keys))

    def scroll(self, clicks: int, x: int | None = None, y: int | None = None) -> None:
        self.events.append(("scroll", (clicks, x, y)))


def _node(name: str = "Submit") -> UIElementNode:
    return UIElementNode(
        element_id="ctrl-1",
        name=name,
        control_type="ButtonControl",
        bounds=BoundingBox(x=100, y=200, width=80, height=40),
        source=GroundSource.UIA_FAST_PATH,
    )


def test_direct_desktop_executes_only_named_commit_without_approval():
    bus = InMemoryEventBus()
    gate = DesktopCommandGate("Click Submit", bus=bus)
    step = PlannedStep(intent="Submit", action_type="click", target=_node("Submit"),
                       risk_tier=RiskTier.EXTERNAL_COMMIT)
    assert gate.gate_step(step,run_id="direct").allowed
    unrelated=step.model_copy(update={"target":_node("Delete")})
    decision=gate.gate_step(unrelated,run_id="direct")
    assert not decision.allowed and not decision.requires_approval
    assert not bus.history(topic=EventTopic.APPROVAL_REQUESTED,run_id="direct")


def test_policy_gate_permits_read_and_reversible_without_hitl() -> None:
    gate = PolicyGate()
    read_step = PlannedStep(
        intent="Read invoice total",
        action_type="read",
        target=_node("Total"),
        risk_tier=RiskTier.SAFE_READ,
    )
    type_step = PlannedStep(
        intent="Type vendor reference",
        action_type="type",
        target=_node("Reference"),
        sanitized_payload="[INVOICE_ID_1]",
        risk_tier=RiskTier.REVERSIBLE_UI,
    )

    assert gate.evaluate(read_step).allowed is True
    assert gate.evaluate(type_step).allowed is True


def test_policy_gate_blocks_external_commit_and_enforces_edit_reapproval() -> None:
    bus = InMemoryEventBus()
    gate = PolicyGate(bus=bus)
    commit_step = PlannedStep(
        step_id="step-pay",
        intent="Submit wire payment",
        action_type="click",
        target=_node("Pay Now"),
        sanitized_payload="pay [CARD_1]",
        risk_tier=RiskTier.REVERSIBLE_UI,  # classifier must upgrade to EXTERNAL_COMMIT
    )

    assert ActionRiskClassifier().classify(commit_step) == RiskTier.EXTERNAL_COMMIT

    initial = gate.evaluate(commit_step, run_id="run-g1")
    assert initial.allowed is False
    assert initial.requires_approval is True
    assert len(bus.history(topic=EventTopic.APPROVAL_REQUESTED, run_id="run-g1")) == 1

    # Inline edit requires a second confirmation before execution
    edited = gate.apply_decision(
        commit_step,
        ApprovalDecision(
            step_id="step-pay",
            approved=True,
            edited_payload="pay [CARD_2]",
        ),
        run_id="run-g1",
    )
    assert edited.allowed is False
    assert edited.requires_approval is True
    assert edited.effective_payload == "pay [CARD_2]"

    # Final confirmation after edit allows execution
    final = gate.apply_decision(
        commit_step.model_copy(update={"sanitized_payload": "pay [CARD_2]"}),
        ApprovalDecision(step_id="step-pay", approved=True),
        run_id="run-g1",
    )
    assert final.allowed is True


def test_policy_gate_rejects_ungrounded_step() -> None:
    gate = PolicyGate()
    ungrounded = PlannedStep(
        intent="Click missing button",
        action_type="click",
        target=None,
        risk_tier=RiskTier.REVERSIBLE_UI,
    )
    decision = gate.evaluate(ungrounded)
    assert decision.allowed is False
    assert "Missing grounded target" in decision.reason


def test_zero_egress_monitor_allows_loopback_and_blocks_external() -> None:
    assert is_loopback_address("127.0.0.1") is True
    assert is_loopback_address("localhost") is True
    assert is_loopback_address("::1") is True
    assert is_loopback_address("8.8.8.8") is False

    bus = InMemoryEventBus()
    monitor = ZeroEgressMonitor(config=GuardConfig(), bus=bus)

    with monitor.session(run_id="run-egress"):
        monitor.inspect_destination("127.0.0.1", 8080)
        monitor.inspect_destination("localhost", 8000)

        with pytest.raises(ZeroEgressViolationError):
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                sock.connect(("93.184.216.34", 443))
            finally:
                sock.close()

    report = monitor.report()
    assert report.cloud_egress_kb == 0.0
    assert report.loopback_connections == 2
    assert report.blocked_attempts == 1
    assert report.zero_egress_verified is False
    assert len(bus.history(topic=EventTopic.EGRESS_ALERT, run_id="run-egress")) == 1


def test_executor_rehydrates_tokens_strictly_at_keystroke_time() -> None:
    bus = InMemoryEventBus()
    vault = EphemeralTokenVault()
    token = vault.tokenize("EMAIL", "secret-vendor@acme.test")
    backend = _StubOSBackend()
    executor = OSKinematicsExecutor(vault=vault, backend=backend, bus=bus)

    step = PlannedStep(
        step_id="step-type-email",
        intent="Fill vendor email field",
        action_type="type",
        target=_node("Vendor Email"),
        sanitized_payload=f"To: {token}",
        risk_tier=RiskTier.REVERSIBLE_UI,
    )

    outcome = executor.execute_step(step, run_id="run-exec")
    assert outcome.executed is True
    assert outcome.target_point == (140, 220)
    assert outcome.rehydrated_char_count == len("To: secret-vendor@acme.test")
    assert ("write_text", "To: secret-vendor@acme.test") in backend.events

    # Raw PII must never appear in outcome detail or bus events
    assert "secret-vendor@acme.test" not in outcome.detail
    events = bus.history(topic=EventTopic.ACTION_EXECUTED, run_id="run-exec")
    assert len(events) == 1
    assert "secret-vendor@acme.test" not in str(events[0].payload)


def test_executor_does_not_detokenize_or_dispatch_when_hitl_aborts() -> None:
    vault = EphemeralTokenVault()
    token = vault.tokenize("CARD", "4111-2222-3333-4444")
    backend = _StubOSBackend()
    executor = OSKinematicsExecutor(vault=vault, backend=backend)

    commit_step = PlannedStep(
        step_id="step-send-card",
        intent="Submit payment card",
        action_type="type",
        target=_node("Card Input"),
        sanitized_payload=token,
        risk_tier=RiskTier.EXTERNAL_COMMIT,
    )

    outcome = executor.execute_step(
        commit_step,
        approval_handler=lambda s: ApprovalDecision(
            step_id=s.step_id,
            approved=False,
            reason="Esc pressed",
        ),
    )
    assert outcome.executed is False
    assert backend.events == []


def test_executor_restores_target_window_focus_before_input() -> None:
    backend = _StubOSBackend()
    executor = OSKinematicsExecutor(backend=backend)
    target = UIElementNode(
        element_id="focused_window",
        name="Calculator",
        control_type="WindowControl",
        bounds=BoundingBox(x=50, y=50, width=300, height=400),
        source=GroundSource.UIA_FAST_PATH,
        window_title="Calculator",
        properties={"hwnd": 4242},
    )
    step = PlannedStep(
        step_id="step-calc",
        intent="Calculate 1+1",
        action_type="type",
        target=target,
        sanitized_payload="1+1=",
        risk_tier=RiskTier.REVERSIBLE_UI,
    )

    outcome = executor.execute_step(step)
    assert outcome.executed is True
    assert backend.events[0] == ("focus_window", (4242, "Calculator"))
    assert backend.events[1] == ("write_text", "1+1=")

    # Read-only actions must not steal or switch window focus
    backend.events.clear()
    read_step = PlannedStep(
        step_id="step-read",
        intent="Inspect Calculator",
        action_type="read",
        target=target,
        risk_tier=RiskTier.SAFE_READ,
    )
    assert executor.execute_step(read_step).executed is True
    assert backend.events == []
