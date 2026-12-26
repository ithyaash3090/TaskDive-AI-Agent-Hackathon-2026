"""Live desktop orchestrator wiring Spotlight HUD to ClosedLoopRuntime."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import threading
import time
from collections.abc import Callable
from contextlib import nullcontext, suppress
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from taskdive import (
    AgentState,
    BoundingBox,
    EventTopic,
    ExecutionEvent,
    TaskDiveConfig,
    VLMConfig,
    recommend_vlm_preset,
)
from taskdive.config import StorageConfig
from taskdive.agents import (
    BlockerClassifier,
    ClosedLoopRuntime,
    InMemoryRecoveryCache,
    OSBackend,
    OSKinematicsExecutor,
    PlannerAgent,
    RecoveryAgent,
    StateVerifier,
)
from taskdive.agents.executor import _focus_win32_window
from taskdive.enclave import CapturedFrame, PIIEnclave, ScreenCapturer
from taskdive.enclave.enclave import RapidOCRAdapter
from taskdive.graph import (
    HybridGroundingRouter,
    LlamaServerClient,
    LlamaServerRunner,
    LlamaVLMGrounder,
    UIATreeBuilder,
    UIATreeSnapshot,
    WindowGeometry,
)
from taskdive.guard import PolicyGate, ZeroEgressMonitor
from taskdive.memory.store import TaskDiveMemoryStore
from taskdive.sandbox import SQLiteAuditLedgerAdapter, TraceExporter
from taskdive.schemas import ApprovalDecision, PlannedStep

if TYPE_CHECKING:
    from taskdive.hud.session import HudSession


def _query_nvidia_vram_mb() -> int | None:
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return None
    proc = subprocess.run(
        [nvidia_smi, "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    line = proc.stdout.strip().splitlines()[0].strip()
    return int(line) if line.isdigit() else None


def _has_vulkan_runtime() -> bool:
    if sys.platform == "win32":
        sys_root = Path(os.environ.get("SYSTEMROOT", r"C:\Windows"))
        return (sys_root / "System32" / "vulkan-1.dll").is_file()
    return shutil.which("vulkaninfo") is not None


def resolve_hud_vlm_config() -> VLMConfig:
    """Choose the tuned local Qwen3-VL-4B VLMConfig matching this machine."""
    vram_mb = _query_nvidia_vram_mb()
    if vram_mb is not None:
        return VLMConfig.for_preset(
            recommend_vlm_preset("cuda", vram_mb), timeout_seconds=35.0
        )
    if _has_vulkan_runtime():
        return VLMConfig.for_preset("balanced", timeout_seconds=60.0)
    return VLMConfig.for_preset("cpu", timeout_seconds=90.0)


def probe_local_vlm(config: VLMConfig | None = None) -> bool:
    """Return True if local loopback llama-server responds healthy."""
    cfg = config or resolve_hud_vlm_config()
    try:
        with LlamaServerClient(cfg) as client:
            return client.health_check().healthy
    except Exception:
        return False


def local_models_available(config: VLMConfig | None = None) -> bool:
    """Return True if llama-server binary and local Qwen3-VL GGUF weights exist."""
    cfg = config or resolve_hud_vlm_config()
    if not cfg.model_path.is_file() or not cfg.mmproj_path.is_file():
        return False
    try:
        LlamaServerRunner(cfg).resolve_binary()
        return True
    except FileNotFoundError:
        return False


def prewarm_ocr_adapter() -> RapidOCRAdapter | None:
    """Initialize RapidOCR/ONNXRuntime before Qt QApplication starts on Windows."""
    try:
        adapter = RapidOCRAdapter()
        adapter._get_engine()
        return adapter
    except Exception:
        return None


def _is_valid_hwnd(hwnd: int | None) -> bool:
    if not hwnd or sys.platform != "win32":
        return False
    try:
        return bool(ctypes.windll.user32.IsWindow(hwnd))
    except Exception:
        return False


class LiveHudRunner:
    """Executes real Spotlight commands off the GUI thread via ClosedLoopRuntime."""

    def __init__(
        self,
        session: HudSession,
        spotlight: Any | None = None,
        *,
        config: VLMConfig | None = None,
        storage: StorageConfig | None = None,
        client_factory: Callable[[VLMConfig], LlamaServerClient] | None = None,
        frame_provider: Callable[[], CapturedFrame | np.ndarray] | None = None,
        uia_provider: Callable[[], UIATreeSnapshot] | None = None,
        backend: OSBackend | None = None,
        ocr_fn: Any = None,
        connect_session: bool = True,
        auto_start_vlm: bool = False,
    ) -> None:
        self.session = session
        self.spotlight = spotlight
        self.config = config or resolve_hud_vlm_config()
        self.storage = storage or StorageConfig()
        self._client_factory = client_factory or LlamaServerClient
        self._custom_frame_provider = frame_provider
        self._custom_uia_provider = uia_provider
        self._backend = backend
        self._ocr_fn = ocr_fn
        self._auto_start_vlm = auto_start_vlm
        self._owned_server: LlamaServerRunner | None = None
        self._active_threads: set[threading.Thread] = set()
        self._lock = threading.Lock()
        self._closed = False
        if connect_session:
            session.commandRequested.connect(self.begin)

    def ensure_vlm_ready(self) -> None:
        """Start local loopback llama-server on demand when auto_start_vlm is enabled."""
        if not self._auto_start_vlm or probe_local_vlm(self.config):
            return
        with self._lock:
            if probe_local_vlm(self.config):
                return
            if self._owned_server is None:
                runner = LlamaServerRunner(self.config)
                runner.start(wait_ready=True, timeout_seconds=45.0)
                self._owned_server = runner

    def run_sync(
        self, run_id: str, command: str, target_hwnd: int | None = None
    ) -> None:
        """Execute one live run synchronously (used for hybrid NLP->Vision handoff)."""
        if self._closed:
            return
        self.ensure_vlm_ready()
        self._run_worker(run_id, command, target_hwnd)

    def begin(self, run_id: str, command: str) -> None:
        """Launch one background live ClosedLoopRuntime run."""
        if self._closed:
            return
        target_hwnd = (
            getattr(self.spotlight, "last_external_hwnd", None)
            if self.spotlight is not None
            else None
        )
        if self.spotlight is not None and hasattr(self.spotlight, "hide"):
            self.spotlight.hide()
        if _is_valid_hwnd(target_hwnd):
            _focus_win32_window(hwnd=target_hwnd)
        worker = threading.Thread(
            target=self._run_worker,
            args=(run_id, command, target_hwnd),
            daemon=True,
        )
        with self._lock:
            self._active_threads.add(worker)
        worker.start()

    def close(self) -> None:
        """Prevent new runs, interrupt active HITL waits, and stop owned server."""
        self._closed = True
        self.session.interrupt()
        with self._lock:
            server = self._owned_server
            self._owned_server = None
        if server is not None:
            server.stop()

    def wait_all(self, timeout_seconds: float = 5.0) -> None:
        """Join running worker threads cleanly (primarily for testing)."""
        with self._lock:
            threads = list(self._active_threads)
        for thread in threads:
            thread.join(timeout=timeout_seconds)

    def _default_frame_provider(self) -> Callable[[], CapturedFrame | np.ndarray]:
        capturer = ScreenCapturer()
        return lambda: capturer.capture_monitor(1)

    def _default_uia_provider(
        self, hud_hwnd: int | None, target_hwnd: int | None
    ) -> Callable[[], UIATreeSnapshot]:
        builder = UIATreeBuilder()

        def provide() -> UIATreeSnapshot:
            hwnd_to_walk: int | None = None
            if sys.platform == "win32":
                try:
                    fg = int(ctypes.windll.user32.GetForegroundWindow())
                    if (
                        fg
                        and hud_hwnd
                        and fg == hud_hwnd
                        and _is_valid_hwnd(target_hwnd)
                    ):
                        hwnd_to_walk = target_hwnd
                except Exception:
                    hwnd_to_walk = None
            try:
                return builder.build_snapshot(hwnd=hwnd_to_walk)
            except Exception:
                return UIATreeSnapshot(
                    window=WindowGeometry(
                        hwnd=0,
                        title="Desktop",
                        class_name="Desktop",
                        bounds=BoundingBox(x=0, y=0, width=1920, height=1080),
                    ),
                    nodes=[],
                    build_time_ms=0.0,
                )

        return provide

    def _build_hitl_reviewer(
        self, run_id: str, adapter: SQLiteAuditLedgerAdapter
    ) -> Callable[[PlannedStep, ExecutionEvent], ApprovalDecision]:
        def review_handler(step: PlannedStep, ev: ExecutionEvent) -> ApprovalDecision:
            request_id = str(ev.payload.get("request_id", ""))
            done = threading.Event()
            holder: dict[str, ApprovalDecision] = {}

            def on_event(incoming: ExecutionEvent) -> None:
                if incoming.run_id != run_id:
                    return
                if (
                    incoming.topic == EventTopic.APPROVAL_DECIDED
                    and str(incoming.payload.get("request_id", "")) == request_id
                ):
                    holder["decision"] = ApprovalDecision(
                        step_id=step.step_id,
                        approved=bool(incoming.payload.get("approved", False)),
                        edited_payload=incoming.payload.get("edited_payload"),
                        reason=incoming.payload.get("reason"),
                        requires_reapproval=bool(
                            incoming.payload.get("requires_reapproval", False)
                        ),
                    )
                    done.set()
                elif (
                    incoming.topic == EventTopic.AGENT_STATE_CHANGED
                    and incoming.payload.get("state") == AgentState.INTERRUPTED.value
                ):
                    holder["decision"] = ApprovalDecision(
                        step_id=step.step_id,
                        approved=False,
                        reason="operator_interrupt",
                    )
                    done.set()

            unsub = self.session.bus.subscribe("*", on_event)
            try:
                while not done.is_set() and not self._closed:
                    done.wait(0.1)
            finally:
                unsub()

            decision = holder.get(
                "decision",
                ApprovalDecision(
                    step_id=step.step_id,
                    approved=False,
                    reason="session_closed",
                ),
            )
            adapter.record_approval(
                step.step_id,
                {
                    "decision": "APPROVED" if decision.approved else "ABORTED",
                    "target": step.target.name if step.target else "",
                    "sanitized_payload": step.sanitized_payload,
                    "request_id": request_id,
                },
            )
            return decision

        return review_handler

    def _run_worker(self, run_id: str, command: str, target_hwnd: int | None) -> None:
        com_ctx = nullcontext()
        if sys.platform == "win32":
            try:
                import uiautomation as auto

                com_ctx = auto.UIAutomationInitializerInThread()
            except Exception:
                com_ctx = nullcontext()

        hud_hwnd = (
            int(self.spotlight.winId())
            if self.spotlight is not None and hasattr(self.spotlight, "winId")
            else None
        )
        frame_fn = self._custom_frame_provider or self._default_frame_provider()
        uia_fn = self._custom_uia_provider or self._default_uia_provider(
            hud_hwnd, target_hwnd
        )
        store = TaskDiveMemoryStore(self.storage.sqlite_path)
        bus = self.session.bus
        adapter = SQLiteAuditLedgerAdapter(store=store, bus=bus)

        try:
            with com_ctx:
                enclave = PIIEnclave(ocr_fn=self._ocr_fn, bus=bus)

                def _capture_verified(ev: ExecutionEvent) -> None:
                    if ev.run_id == run_id and ev.payload.get("passed") is True:
                        sid = str(ev.payload.get("step_id", ""))
                        if sid:
                            masked, _ = enclave.process_frame(frame_fn())
                            adapter.capture_step_frame(sid, masked)

                unsub_frame = bus.subscribe(
                    EventTopic.STATE_VERIFIED, _capture_verified
                )
                client = self._client_factory(self.config)
                try:
                    router = HybridGroundingRouter(
                        vlm_grounder=LlamaVLMGrounder(client),
                        bus=bus,
                        max_roi_crop_px=self.config.max_roi_crop_px,
                    )
                    planner = PlannerAgent(
                        client=client,
                        enclave=enclave,
                        bus=bus,
                        config=TaskDiveConfig(vlm=self.config),
                    )
                    policy_gate = PolicyGate(bus=bus)
                    executor = OSKinematicsExecutor(
                        vault=enclave.vault,
                        policy_gate=policy_gate,
                        backend=self._backend,
                        bus=bus,
                        post_action_delay_s=(0.45 if self._backend is None else 0.0),
                    )
                    verifier = StateVerifier(ssim_change_threshold=0.9985)
                    recovery = RecoveryAgent(
                        store=InMemoryRecoveryCache(),
                        classifier=BlockerClassifier(client=client, enclave=enclave),
                        executor=executor,
                        router=router,
                        bus=bus,
                        sleep_fn=(
                            (lambda _: None) if self._backend is not None else time.sleep
                        ),
                    )
                    egress = ZeroEgressMonitor(bus=bus)
                    runtime = ClosedLoopRuntime(
                        enclave=enclave,
                        router=router,
                        planner=planner,
                        policy_gate=policy_gate,
                        executor=executor,
                        verifier=verifier,
                        recovery=recovery,
                        egress_monitor=egress,
                        audit_ledger=adapter,
                        bus=bus,
                    )
                    with client, planner, runtime:
                        runtime.run(
                            command=command,
                            frame_provider=frame_fn,
                            uia_provider=uia_fn,
                            review_handler=self._build_hitl_reviewer(run_id, adapter),
                            run_id=run_id,
                        )
                finally:
                    unsub_frame()

                if not self._closed:
                    bundle = TraceExporter().export_from_memory(
                        store,
                        run_id,
                        masked_frames=adapter.masked_frames,
                    )
                    self.storage.traces_dir.mkdir(parents=True, exist_ok=True)
                    TraceExporter().export_json(
                        bundle, self.storage.traces_dir / f"{run_id}.json"
                    )
        except Exception as exc:
            print(f"[TaskDive Live] Run {run_id} failed: {exc}", file=sys.stderr)
            with suppress(Exception):
                bus.publish(
                    ExecutionEvent(
                        topic=EventTopic.AGENT_STATE_CHANGED,
                        run_id=run_id,
                        source_agent="live",
                        payload={"state": AgentState.FAILED.value, "detail": str(exc)},
                    )
                )
        finally:
            store.close()
            with self._lock:
                self._active_threads.discard(threading.current_thread())
