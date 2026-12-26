"""0 KB Cloud Egress socket telemetry monitor and loopback enforcement."""

from __future__ import annotations

import ipaddress
import socket
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, Field

from taskdive.bus import InMemoryEventBus
from taskdive.config import GuardConfig
from taskdive.schemas import EventTopic, ExecutionEvent


class ZeroEgressViolationError(PermissionError):
    """Raised when an agent attempts non-loopback network egress."""


class EgressViolation(BaseModel):
    """Recorded non-loopback socket connection attempt."""

    timestamp_utc: datetime = Field(default_factory=lambda: datetime.now(UTC))
    destination: str
    port: int = 0
    protocol: str = "tcp"
    bytes_attempted: int = 0
    blocked: bool = True


class EgressTelemetryReport(BaseModel):
    """Summary of network socket telemetry during an agent run."""

    run_id: str = ""
    cloud_egress_kb: float = 0.0
    loopback_connections: int = 0
    blocked_attempts: int = 0
    violations: list[EgressViolation] = Field(default_factory=list)
    zero_egress_verified: bool = True


def is_loopback_address(host: str) -> bool:
    """Return True if host resolves syntactically to a local loopback address."""
    cleaned = host.strip().lower().strip("[]")
    if not cleaned:
        return True
    if cleaned in {"localhost", "127.0.0.1", "::1"}:
        return True
    if "%" in cleaned:
        cleaned = cleaned.split("%", 1)[0]
    try:
        ip = ipaddress.ip_address(cleaned)
        if ip.is_loopback:
            return True
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
            return ip.ipv4_mapped.is_loopback
        return False
    except ValueError:
        return False


def _extract_host_port(address: Any) -> tuple[str, int]:
    if isinstance(address, tuple) and len(address) >= 2:
        return str(address[0]), int(address[1])
    if isinstance(address, str):
        return address, 0
    return str(address), 0


class ZeroEgressMonitor:
    """Monitors and enforces 0 KB non-loopback socket egress during agent runs."""

    def __init__(
        self,
        config: GuardConfig | None = None,
        bus: InMemoryEventBus | None = None,
        run_id: str = "",
    ) -> None:
        self.config = config or GuardConfig()
        self._bus = bus
        self.run_id = run_id
        self._lock = threading.RLock()
        self._active = False
        self._loopback_connections = 0
        self._external_bytes = 0
        self._violations: list[EgressViolation] = []
        self._orig_connect: Any = None
        self._orig_connect_ex: Any = None
        self._orig_sendto: Any = None

    def inspect_destination(
        self,
        host: str,
        port: int = 0,
        *,
        protocol: str = "tcp",
        bytes_attempted: int = 0,
    ) -> None:
        """Validate a socket destination; block and alert on non-loopback targets."""
        if is_loopback_address(host):
            with self._lock:
                self._loopback_connections += 1
            return

        enforce = self.config.enforce_zero_egress
        violation = EgressViolation(
            destination=host,
            port=port,
            protocol=protocol,
            bytes_attempted=max(0, bytes_attempted),
            blocked=enforce,
        )
        with self._lock:
            self._violations.append(violation)
            if not enforce:
                self._external_bytes += max(0, bytes_attempted)

        if self._bus is not None and self.run_id:
            self._bus.publish(
                ExecutionEvent(
                    topic=EventTopic.EGRESS_ALERT,
                    run_id=self.run_id,
                    source_agent="guard",
                    payload={
                        "destination": host,
                        "port": port,
                        "protocol": protocol,
                        "blocked": enforce,
                    },
                )
            )

        if enforce:
            raise ZeroEgressViolationError(
                f"Blocked non-loopback egress attempt to {host}:{port} ({protocol})."
            )

    def start(self, run_id: str | None = None) -> None:
        """Install socket hooks to monitor all outbound connect/sendto calls."""
        with self._lock:
            if run_id is not None:
                self.run_id = run_id
            if self._active:
                return

            monitor = self
            orig_connect = socket.socket.connect
            orig_connect_ex = socket.socket.connect_ex
            orig_sendto = socket.socket.sendto

            def guarded_connect(sock: socket.socket, address: Any) -> Any:
                if sock.family in (socket.AF_INET, socket.AF_INET6):
                    host, port = _extract_host_port(address)
                    monitor.inspect_destination(host, port, protocol="tcp")
                return orig_connect(sock, address)

            def guarded_connect_ex(sock: socket.socket, address: Any) -> int:
                if sock.family in (socket.AF_INET, socket.AF_INET6):
                    host, port = _extract_host_port(address)
                    monitor.inspect_destination(host, port, protocol="tcp")
                return orig_connect_ex(sock, address)

            def guarded_sendto(sock: socket.socket, data: Any, *args: Any) -> int:
                if sock.family in (socket.AF_INET, socket.AF_INET6) and args:
                    host, port = _extract_host_port(args[-1])
                    size = len(data) if hasattr(data, "__len__") else 0
                    monitor.inspect_destination(
                        host,
                        port,
                        protocol="udp",
                        bytes_attempted=size,
                    )
                return orig_sendto(sock, data, *args)

            self._orig_connect = orig_connect
            self._orig_connect_ex = orig_connect_ex
            self._orig_sendto = orig_sendto
            socket.socket.connect = guarded_connect  # type: ignore[method-assign]
            socket.socket.connect_ex = guarded_connect_ex  # type: ignore[method-assign]
            socket.socket.sendto = guarded_sendto  # type: ignore[method-assign]
            self._active = True

    def stop(self) -> EgressTelemetryReport:
        """Restore original socket methods and return the telemetry report."""
        with self._lock:
            if self._active:
                if self._orig_connect is not None:
                    socket.socket.connect = self._orig_connect  # type: ignore[method-assign]
                if self._orig_connect_ex is not None:
                    socket.socket.connect_ex = self._orig_connect_ex  # type: ignore[method-assign]
                if self._orig_sendto is not None:
                    socket.socket.sendto = self._orig_sendto  # type: ignore[method-assign]
                self._active = False
            return self.report()

    def report(self) -> EgressTelemetryReport:
        """Return current 0 KB Cloud Egress telemetry summary."""
        with self._lock:
            cloud_kb = round(self._external_bytes / 1024.0, 4)
            return EgressTelemetryReport(
                run_id=self.run_id,
                cloud_egress_kb=cloud_kb,
                loopback_connections=self._loopback_connections,
                blocked_attempts=sum(1 for v in self._violations if v.blocked),
                violations=list(self._violations),
                zero_egress_verified=(len(self._violations) == 0 and cloud_kb == 0.0),
            )

    @contextmanager
    def session(self, run_id: str | None = None) -> Iterator[ZeroEgressMonitor]:
        """Context manager wrapping an agent run with active socket monitoring."""
        self.start(run_id=run_id)
        try:
            yield self
        finally:
            self.stop()
