"""Unit tests for the loopback llama-server VLM client and process wrapper."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from taskdive.config import VLMConfig
from taskdive.graph import (
    LlamaServerClient,
    LlamaServerRunner,
    VLMOutputParseError,
    VLMTimeoutError,
    VLMUnavailableError,
    extract_json_payload,
)


class _SampleTarget(BaseModel):
    x: int
    y: int
    label: str


def test_extract_json_payload_handles_raw_fenced_and_prose() -> None:
    assert extract_json_payload('{"x": 10, "y": 20}') == {"x": 10, "y": 20}
    fenced = 'Result:\n```json\n{"x": 5, "y": 8, "label": "Submit"}\n```'
    assert extract_json_payload(fenced) == {"x": 5, "y": 8, "label": "Submit"}
    prose = 'Target located at {"x": 42, "y": 99, "label": "Pay {Now}"} done.'
    assert extract_json_payload(prose) == {"x": 42, "y": 99, "label": "Pay {Now}"}

    with pytest.raises(VLMOutputParseError):
        extract_json_payload("no structured object here")


def test_health_check_states() -> None:
    def ok_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.host == "127.0.0.1"
        return httpx.Response(
            200, json={"status": "ok", "slots_idle": 1, "slots_processing": 0}
        )

    with LlamaServerClient(
        VLMConfig(), transport=httpx.MockTransport(ok_handler)
    ) as client:
        status = client.health_check()
        assert status.healthy is True
        assert status.status == "ok"
        assert status.slots_idle == 1

    def loading_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"status": "loading model"})

    with LlamaServerClient(
        VLMConfig(), transport=httpx.MockTransport(loading_handler)
    ) as client:
        status = client.health_check()
        assert status.healthy is False
        assert status.status == "loading model"

    def down_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    with LlamaServerClient(
        VLMConfig(), transport=httpx.MockTransport(down_handler)
    ) as client:
        status = client.health_check()
        assert status.healthy is False
        assert status.status == "unreachable"


def test_wait_until_ready_recovers_after_loading_or_times_out() -> None:
    calls = {"n": 0}

    def flaky_handler(_: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(503, json={"status": "loading"})
        return httpx.Response(200, json={"status": "ok"})

    with LlamaServerClient(
        VLMConfig(), transport=httpx.MockTransport(flaky_handler)
    ) as client:
        ready = client.wait_until_ready(timeout_seconds=2.0, poll_interval=0.01)
        assert ready.healthy is True
        assert calls["n"] == 3

    def stuck_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(503, json={"status": "loading"})

    with (
        LlamaServerClient(
            VLMConfig(), transport=httpx.MockTransport(stuck_handler)
        ) as client,
        pytest.raises(VLMTimeoutError),
    ):
        client.wait_until_ready(timeout_seconds=0.05, poll_interval=0.01)


def test_infer_vision_json_and_typed_validation() -> None:
    fake_png = b"\x89PNG\r\n\x1a\nfakepayload"
    expected_b64 = base64.b64encode(fake_png).decode("ascii")

    def chat_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content.decode("utf-8"))
        assert payload["response_format"] == {"type": "json_object"}
        img_block = payload["messages"][1]["content"][0]
        assert img_block["image_url"]["url"] == f"data:image/png;base64,{expected_b64}"
        return httpx.Response(
            200,
            json={
                "model": "Qwen3VL-4B-Instruct-Q4_K_M",
                "choices": [
                    {
                        "message": {
                            "content": '```json\n{"x": 120, "y": 45, "label": "Save"}\n```'
                        }
                    }
                ],
                "usage": {"prompt_tokens": 110, "completion_tokens": 14},
            },
        )

    with LlamaServerClient(
        VLMConfig(), transport=httpx.MockTransport(chat_handler)
    ) as client:
        parsed_model, result = client.infer_typed(
            _SampleTarget,
            system_prompt="Locate control",
            user_prompt="Find Save button",
            image_bytes=fake_png,
        )
        assert parsed_model == _SampleTarget(x=120, y=45, label="Save")
        assert result.prompt_tokens == 110
        assert result.completion_tokens == 14


def test_infer_error_handling_timeout_unavailable_and_schema_mismatch() -> None:
    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with (
        LlamaServerClient(
            VLMConfig(), transport=httpx.MockTransport(timeout_handler)
        ) as client,
        pytest.raises(VLMTimeoutError),
    ):
        client.infer_vision_json("sys", "usr")

    def connect_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with (
        LlamaServerClient(
            VLMConfig(), transport=httpx.MockTransport(connect_handler)
        ) as client,
        pytest.raises(VLMUnavailableError),
    ):
        client.infer_vision_json("sys", "usr")

    def bad_schema_handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": '{"x": "not-int"}'}}]},
        )

    with (
        LlamaServerClient(
            VLMConfig(), transport=httpx.MockTransport(bad_schema_handler)
        ) as client,
        pytest.raises(VLMOutputParseError),
    ):
        client.infer_typed(_SampleTarget, "sys", "usr")


def test_llama_server_runner_builds_loopback_command(tmp_path: Path) -> None:
    fake_bin = tmp_path / "llama-server.exe"
    fake_bin.write_bytes(b"")
    cfg = VLMConfig(
        host="127.0.0.1",
        port=8095,
        model_path=tmp_path / "model.gguf",
        mmproj_path=tmp_path / "mmproj.gguf",
        context_length=4096,
        gpu_layers=32,
    )
    runner = LlamaServerRunner(cfg)
    cmd = runner.build_command(binary=fake_bin)
    assert cmd == [
        str(fake_bin),
        "-m",
        str(tmp_path / "model.gguf"),
        "--mmproj",
        str(tmp_path / "mmproj.gguf"),
        "--host",
        "127.0.0.1",
        "--port",
        "8095",
        "-c",
        "4096",
        "-ngl",
        "32",
    ]
