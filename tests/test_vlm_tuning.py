"""Unit tests for Qwen3-VL-4B-Instruct llama-server tuning presets."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from taskdive import TaskDiveConfig, VLMConfig, recommend_vlm_preset
from taskdive.config import VLM_TUNING_PRESETS
from taskdive.graph import LlamaServerClient, LlamaServerRunner


class _Ack(BaseModel):
    ok: bool


def test_vlm_tuning_presets_respect_slos_and_quantization() -> None:
    budget = TaskDiveConfig.load_budget()
    assert set(VLM_TUNING_PRESETS) == {"low_vram", "balanced", "high_vram", "cpu"}

    for name in VLM_TUNING_PRESETS:
        cfg = VLMConfig.for_preset(name)
        assert cfg.max_roi_crop_px <= budget.max_roi_crop_px
        assert cfg.kv_cache_type == "q8_0"
        assert cfg.parallel_slots == 1
        assert cfg.repeat_penalty == pytest.approx(1.08)

    assert recommend_vlm_preset("cpu", None) == "cpu"
    assert recommend_vlm_preset("cuda", 4096) == "low_vram"
    assert recommend_vlm_preset("vulkan", None) == "balanced"
    assert recommend_vlm_preset("cuda", 8192) == "high_vram"

    with pytest.raises(ValueError, match="Unknown VLM preset"):
        VLMConfig.for_preset("nonexistent")

    with pytest.raises(ValueError, match="Unsupported kv_cache_type"):
        VLMConfig(kv_cache_type="int2")

    with pytest.raises(ValueError, match="Unsupported flash_attn"):
        VLMConfig(flash_attn="always")


def test_tuned_runner_command_and_sampling_payload(tmp_path: Path) -> None:
    fake_bin = tmp_path / "llama-server.exe"
    fake_bin.write_bytes(b"")
    cfg = VLMConfig.for_preset(
        "low_vram",
        model_path=tmp_path / "qwen.gguf",
        mmproj_path=tmp_path / "mmproj.gguf",
        threads=8,
    )
    cmd = LlamaServerRunner(cfg).build_command(binary=fake_bin)
    assert cmd == [
        str(fake_bin),
        "-m",
        str(tmp_path / "qwen.gguf"),
        "--mmproj",
        str(tmp_path / "mmproj.gguf"),
        "--host",
        "127.0.0.1",
        "--port",
        "8080",
        "-c",
        "4096",
        "-ngl",
        "99",
        "-b",
        "512",
        "-ub",
        "256",
        "-fa",
        "on",
        "-ctk",
        "q8_0",
        "-ctv",
        "q8_0",
        "-np",
        "1",
        "-t",
        "8",
        "--repeat-penalty",
        "1.08",
    ]

    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"ok": true}'}}]}
        )

    with LlamaServerClient(cfg, transport=httpx.MockTransport(handler)) as client:
        parsed, _ = client.infer_typed(_Ack, "sys", "usr")

    assert parsed.ok is True
    assert captured[0]["top_p"] == pytest.approx(0.9)
    assert captured[0]["repeat_penalty"] == pytest.approx(1.08)
    assert captured[0]["presence_penalty"] == pytest.approx(0.15)


def test_live_4b_json_coercions_handle_empty_dicts_and_null_bbox() -> None:
    from taskdive.agents.planner import _RawPlanResponse
    from taskdive.agents.recovery import _RawVLMRecovery

    plan = _RawPlanResponse.model_validate(
        {
            "steps": [
                {
                    "intent": "Click Next",
                    "action_type": "click",
                    "target_element_id": {},
                    "sanitized_payload": {},
                    "risk_tier": "REVERSIBLE_UI",
                }
            ]
        }
    )
    assert plan.steps[0].target_element_id is None
    assert plan.steps[0].sanitized_payload is None

    rec = _RawVLMRecovery.model_validate(
        {
            "blocker_class": "MODAL_POPUP",
            "recovery_action": "click",
            "target_description": "Dismiss",
            "bbox_1000": [None, None, None, None],
            "wait_ms": None,
        }
    )
    assert rec.bbox_1000 is None
    assert rec.wait_ms == 0
