"""Unit tests for adaptive recovery crops and low-token recovery VLM prompts."""

from __future__ import annotations

import io
import json

import httpx
import numpy as np
from PIL import Image

from taskdive import (
    BlockerClass,
    BoundingBox,
    GroundSource,
    PlannedStep,
    RiskTier,
    UIElementNode,
    VLMConfig,
)
from taskdive.agents import (
    BlockerClassifier,
    OSKinematicsExecutor,
    RecoveryAgent,
)
from taskdive.graph import (
    RECOVERY_CROP_PROFILES,
    ROICropSpec,
    HybridGroundingRouter,
    LlamaServerClient,
    build_recovery_prompt,
    compute_adaptive_recovery_crop,
)


class _SpyBackend:
    def __init__(self) -> None:
        self.clicks: list[tuple[int, int]] = []

    def move_to(self, x: int, y: int, duration: float = 0.12) -> None:
        return None

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> None:
        self.clicks.append((x, y))

    def write_text(self, text: str, interval: float = 0.01) -> None:
        return None

    def press_key(self, key: str) -> None:
        return None

    def hotkey(self, *keys: str) -> None:
        return None

    def scroll(
        self, clicks: int, x: int | None = None, y: int | None = None
    ) -> None:
        return None


def test_adaptive_recovery_crop_profiles_and_retry_widening() -> None:
    focus = BoundingBox(x=800, y=500, width=140, height=40)

    spinner_crop, spinner_prof = compute_adaptive_recovery_crop(
        1920,
        1080,
        focus_box=focus,
        blocker=BlockerClass.SPINNER_WAIT,
        retry_attempt=1,
    )
    layout_crop, layout_prof = compute_adaptive_recovery_crop(
        1920,
        1080,
        focus_box=focus,
        blocker=BlockerClass.LAYOUT_SHIFT,
        retry_attempt=1,
    )
    retry2_crop, retry2_prof = compute_adaptive_recovery_crop(
        1920,
        1080,
        focus_box=focus,
        blocker=BlockerClass.SPINNER_WAIT,
        retry_attempt=2,
    )

    assert spinner_prof == RECOVERY_CROP_PROFILES[BlockerClass.SPINNER_WAIT]
    assert spinner_prof.max_side_px < layout_prof.max_side_px
    assert spinner_crop.width < layout_crop.width
    assert spinner_crop.width < 1920
    assert retry2_prof.padding_px > spinner_prof.padding_px
    assert retry2_crop.width > spinner_crop.width

    fallback_crop, _ = compute_adaptive_recovery_crop(
        320,
        240,
        focus_box=BoundingBox(x=400, y=500, width=80, height=40),
        blocker=BlockerClass.MODAL_POPUP,
    )
    assert fallback_crop == BoundingBox(x=0, y=0, width=320, height=240)


def test_compact_recovery_prompt_cuts_tokens_and_embeds_grid_context() -> None:
    spec = ROICropSpec(
        screen_width=1920,
        screen_height=1080,
        crop_box=BoundingBox(x=640, y=340, width=460, height=360),
        encoded_width=460,
        encoded_height=360,
        scale_factor=1.0,
        grid_cols=6,
        grid_rows=6,
    )
    compact = build_recovery_prompt(
        "Click Continue",
        blocker_hint="Cookie modal visible",
        active_window="Browser",
        spec=spec,
        recent_blockers=("SPINNER_WAIT",),
        compact=True,
    )
    verbose = build_recovery_prompt(
        "Click Continue",
        blocker_hint="Cookie modal visible",
        active_window="Browser",
        spec=spec,
        recent_blockers=("SPINNER_WAIT",),
        compact=False,
    )

    assert len(compact.system_prompt) < len(verbose.system_prompt)
    assert len(compact.user_prompt) < len(verbose.user_prompt)
    assert "6x6" in compact.system_prompt
    assert "bbox_1000" in compact.expected_keys
    assert "SPINNER_WAIT" in compact.user_prompt
    for blocker in BlockerClass:
        assert blocker.value in compact.system_prompt


def test_recovery_agent_uses_cropped_roi_max_tokens_and_single_shot_bbox() -> None:
    captured_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_payloads.append(body)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "content": json.dumps(
                                {
                                    "blocker_class": "MODAL_POPUP",
                                    "recovery_action": "click",
                                    "target_description": "Dismiss banner",
                                    "bbox_1000": [400, 400, 600, 600],
                                    "wait_ms": 0,
                                    "risk_tier": "REVERSIBLE_UI",
                                    "rationale": "Click dismiss directly",
                                }
                            )
                        }
                    }
                ]
            },
        )

    client = LlamaServerClient(VLMConfig(), transport=httpx.MockTransport(handler))
    backend = _SpyBackend()
    executor = OSKinematicsExecutor(backend=backend)
    frame = np.full((1080, 1920, 3), 240, dtype=np.uint8)
    step = PlannedStep(
        step_id="step-dyn-1",
        intent="Click Save",
        action_type="click",
        target=UIElementNode(
            element_id="btn_save",
            name="Save",
            control_type="Button",
            bounds=BoundingBox(x=900, y=500, width=120, height=40),
            source=GroundSource.UIA_FAST_PATH,
            window_title="Dynamic App",
        ),
        risk_tier=RiskTier.REVERSIBLE_UI,
    )

    router_calls: list[str] = []

    class _CountingRouter(HybridGroundingRouter):
        def ground(self, *args, **kwargs):
            router_calls.append("called")
            return super().ground(*args, **kwargs)

    with client:
        agent = RecoveryAgent(
            classifier=BlockerClassifier(client=client),
            executor=executor,
            router=_CountingRouter(),
        )
        outcome = agent.recover(
            step,
            None,
            app_signature="Dynamic App",
            masked_frame=frame,
            attempt=1,
            max_attempts=2,
        )

    assert outcome.healed is True
    assert outcome.blocker == BlockerClass.MODAL_POPUP
    assert len(captured_payloads) == 1
    assert captured_payloads[0]["max_tokens"] == 240

    img_part = captured_payloads[0]["messages"][1]["content"][0]["image_url"]["url"]
    b64_data = img_part.split(",", 1)[1]
    import base64

    with Image.open(io.BytesIO(base64.b64decode(b64_data))) as sent_img:
        assert sent_img.width < 1920
        assert sent_img.height < 1080

    assert router_calls == []
    assert len(backend.clicks) == 1
    cx, cy = backend.clicks[0]
    assert 800 <= cx <= 1120
    assert 400 <= cy <= 640
