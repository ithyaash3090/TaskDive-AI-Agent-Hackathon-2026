"""Loopback-only client and process wrapper for local llama-server VLM inference."""

from __future__ import annotations

import base64
import json
import os
import platform
import re
import shutil
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, Field, ValidationError

from taskdive.config import LOOPBACK_HOSTS, VLMConfig

TModel = TypeVar("TModel", bound=BaseModel)


class VLMClientError(RuntimeError):
    """Base error raised by the local llama-server VLM wrapper."""


class VLMUnavailableError(VLMClientError):
    """Raised when local llama-server cannot be reached or returned a server error."""


class VLMTimeoutError(VLMClientError):
    """Raised when local VLM inference or readiness polling times out."""


class VLMOutputParseError(VLMClientError):
    """Raised when VLM output is missing valid JSON or fails schema validation."""


class HealthStatus(BaseModel):
    """Health snapshot returned by llama-server /health."""

    healthy: bool
    status: str
    slots_idle: int | None = None
    slots_processing: int | None = None
    detail: str = ""


class VLMCompletionResult(BaseModel):
    """Structured response returned from local VLM inference."""

    raw_text: str
    parsed: dict[str, Any]
    latency_ms: float = Field(ge=0.0)
    model: str = "Qwen3-VL-4B-Instruct"
    prompt_tokens: int | None = None
    completion_tokens: int | None = None


def extract_json_payload(raw_text: str) -> dict[str, Any]:
    """Extract a JSON object from raw, markdown-fenced, or prose-wrapped output."""
    text = raw_text.strip()
    if not text:
        raise VLMOutputParseError("Empty response from local VLM.")

    candidates: list[str] = [text]
    if "```" in text:
        parts = text.split("```")
        for idx in range(1, len(parts), 2):
            block = parts[idx].strip()
            if block.lower().startswith("json"):
                block = block[4:].strip()
            if block:
                candidates.append(block)

    for candidate in candidates:
        try:
            loaded = json.loads(candidate)
        except json.JSONDecodeError:
            continue
        if isinstance(loaded, dict):
            return loaded

    start = text.find("{")
    while start != -1:
        depth = 0
        in_string = False
        escaped = False
        for pos in range(start, len(text)):
            ch = text[pos]
            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
            elif ch == '"':
                in_string = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    snippet = text[start : pos + 1]
                    try:
                        loaded = json.loads(snippet)
                    except json.JSONDecodeError:
                        break
                    if isinstance(loaded, dict):
                        return loaded
                    break
        start = text.find("{", start + 1)

    raise VLMOutputParseError(
        f"Could not parse a JSON object from VLM output: {text[:160]!r}"
    )


def _extract_message_text(data: dict[str, Any]) -> str:
    """Extract assistant message text from an OpenAI-style chat completion body."""
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise VLMOutputParseError("VLM response contained no choices.")
    message = choices[0].get("message", {})
    content = message.get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        chunks = [
            str(part.get("text", ""))
            for part in content
            if isinstance(part, dict) and part.get("type") == "text"
        ]
        return "".join(chunks)
    raise VLMOutputParseError(f"Unsupported VLM message content type: {type(content)}")


class LlamaServerClient:
    """Synchronous HTTP client for loopback llama-server VLM endpoints."""

    def __init__(
        self,
        config: VLMConfig | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.config = config or VLMConfig()
        parsed_url = httpx.URL(self.config.base_url)
        host = (parsed_url.host or "").lower()
        if host not in LOOPBACK_HOSTS and f"[{host}]" not in LOOPBACK_HOSTS:
            raise ValueError(
                f"Refusing non-loopback VLM endpoint host '{host}'."
            )
        self._client = httpx.Client(
            base_url=self.config.base_url,
            timeout=self.config.timeout_seconds,
            transport=transport,
            trust_env=False,
        )

    def __enter__(self) -> LlamaServerClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def close(self) -> None:
        """Close the underlying HTTP client pool."""
        self._client.close()

    def serves_configured_model(self) -> bool:
        """Check the loaded GGUF before sending a command to a reused server."""
        try:
            response = self._client.get("/v1/models", timeout=5.0)
            response.raise_for_status()
            models = response.json()["data"]
            return any(
                Path(entry["id"]).name.lower() == self.config.model_path.name.lower()
                for entry in models
            )
        except (httpx.HTTPError, KeyError, TypeError, ValueError):
            return False

    def health_check(self) -> HealthStatus:
        """Query llama-server /health without throwing on unreachable or loading."""
        try:
            resp = self._client.get("/health", timeout=min(self.config.timeout_seconds, 5.0))
        except httpx.TimeoutException as exc:
            return HealthStatus(healthy=False, status="timeout", detail=str(exc))
        except httpx.RequestError as exc:
            return HealthStatus(healthy=False, status="unreachable", detail=str(exc))

        body: dict[str, Any] = {}
        try:
            maybe_json = resp.json()
            if isinstance(maybe_json, dict):
                body = maybe_json
        except ValueError:
            body = {}

        if resp.status_code == 200:
            return HealthStatus(
                healthy=True,
                status=str(body.get("status", "ok")),
                slots_idle=body.get("slots_idle"),
                slots_processing=body.get("slots_processing"),
            )
        if resp.status_code == 503:
            return HealthStatus(
                healthy=False,
                status=str(body.get("status", "loading")),
                detail=resp.text[:200],
            )
        return HealthStatus(
            healthy=False,
            status=f"http_{resp.status_code}",
            detail=resp.text[:200],
        )

    def wait_until_ready(
        self,
        timeout_seconds: float = 30.0,
        poll_interval: float = 0.25,
    ) -> HealthStatus:
        """Poll /health until llama-server reports ready or timeout expires."""
        deadline = time.monotonic() + timeout_seconds
        last_status = HealthStatus(healthy=False, status="unreachable")
        while True:
            last_status = self.health_check()
            if last_status.healthy:
                return last_status
            if time.monotonic() >= deadline:
                raise VLMTimeoutError(
                    f"llama-server not ready within {timeout_seconds:.1f}s "
                    f"(last status: {last_status.status})."
                )
            time.sleep(poll_interval)

    def _stream_object(self, payload, timeout, cancelled):
        """Stop generation at the first complete JSON decision, never a partial token."""
        started = time.perf_counter()
        text = ""
        with self._client.stream(
            "POST", "/v1/chat/completions", json={**payload, "stream": True},
            timeout=timeout,
        ) as response:
            if response.status_code >= 400:
                raise VLMClientError(f"Streaming request failed (HTTP {response.status_code}).")
            for line in response.iter_lines():
                if cancelled():
                    raise VLMClientError("Inference cancelled.")
                if time.perf_counter() - started > timeout:
                    raise VLMTimeoutError("Streaming inference timed out.")
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                    text += chunk["choices"][0]["delta"].get("content") or ""
                except (ValueError, KeyError, IndexError, TypeError, AttributeError) as exc:
                    raise VLMOutputParseError("Malformed local inference stream.") from exc
                if len(text) > 4096:
                    break
                if text.rstrip().endswith("}"):
                    try:
                        parsed = json.loads(text)
                    except ValueError:
                        continue
                    if isinstance(parsed, dict):
                        return VLMCompletionResult(
                            raw_text=text, parsed=parsed,
                            latency_ms=(time.perf_counter() - started) * 1000,
                            model=self.config.model_path.stem,
                        )
        raise VLMOutputParseError("No complete decision in local inference stream.")

    def infer_vision_json(
        self,
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes | None = None,
        image_mime: str = "image/png",
        timeout_seconds: float | None = None,
        max_tokens: int | None = None,
        response_schema: dict[str, Any] | None = None,
        stream_cancelled: Callable[[], bool] | None = None,
    ) -> VLMCompletionResult:
        """Run local /v1/chat/completions inference and return parsed JSON output."""
        user_content: str | list[dict[str, Any]]
        if image_bytes is None:
            user_content = user_prompt
        else:
            b64 = base64.b64encode(image_bytes).decode("ascii")
            user_content = [
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:{image_mime};base64,{b64}"},
                },
                {"type": "text", "text": user_prompt},
            ]

        payload: dict[str, Any] = {
            "model": self.config.model_path.stem,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_content},
            ],
            "temperature": self.config.temperature,
            "max_tokens": (
                max_tokens if max_tokens is not None else self.config.max_tokens
            ),
            "response_format": {"type": "json_object"},
        }
        if response_schema is not None:
            payload["response_format"]["schema"] = response_schema
        if self.config.top_p is not None:
            payload["top_p"] = self.config.top_p
        if self.config.repeat_penalty is not None:
            payload["repeat_penalty"] = self.config.repeat_penalty
        if self.config.presence_penalty is not None:
            payload["presence_penalty"] = self.config.presence_penalty

        req_timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else self.config.timeout_seconds
        )
        t0 = time.perf_counter()
        try:
            if stream_cancelled is not None:
                return self._stream_object(payload, req_timeout, stream_cancelled)
            resp = self._client.post(
                "/v1/chat/completions",
                json=payload,
                timeout=req_timeout,
            )
        except httpx.TimeoutException as exc:
            raise VLMTimeoutError(
                f"Local VLM inference timed out after {req_timeout:.1f}s."
            ) from exc
        except httpx.RequestError as exc:
            raise VLMUnavailableError(
                f"Failed to reach local llama-server at {self.config.base_url}: {exc}"
            ) from exc

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if resp.status_code >= 500:
            raise VLMUnavailableError(
                f"llama-server returned HTTP {resp.status_code}: {resp.text[:200]}"
            )
        if resp.status_code >= 400:
            raise VLMClientError(
                f"llama-server rejected request HTTP {resp.status_code}: "
                f"{resp.text[:200]}"
            )

        try:
            body = resp.json()
        except ValueError as exc:
            raise VLMOutputParseError("llama-server returned non-JSON HTTP body.") from exc

        raw_text = _extract_message_text(body)
        parsed = extract_json_payload(raw_text)
        usage = body.get("usage") if isinstance(body.get("usage"), dict) else {}

        return VLMCompletionResult(
            raw_text=raw_text,
            parsed=parsed,
            latency_ms=round(elapsed_ms, 2),
            model=str(body.get("model", self.config.model_path.stem)),
            prompt_tokens=usage.get("prompt_tokens"),
            completion_tokens=usage.get("completion_tokens"),
        )

    def infer_text(
        self,
        system_prompt: str,
        user_prompt: str,
        *,
        max_tokens: int = 900,
        temperature: float = 0.6,
        repeat_penalty: float = 1.18,
        presence_penalty: float = 0.35,
        timeout_seconds: float | None = None,
    ) -> str:
        """Generate plain text cleanly using the local loopback llama-server."""
        payload: dict[str, Any] = {
            "model": self.config.model_path.stem,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
            "repeat_penalty": repeat_penalty,
            "presence_penalty": presence_penalty,
            "top_p": 0.9,
        }
        req_timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else max(self.config.timeout_seconds, 60.0)
        )
        try:
            resp = self._client.post(
                "/v1/chat/completions",
                json=payload,
                timeout=req_timeout,
            )
        except httpx.TimeoutException as exc:
            raise VLMTimeoutError(
                f"Local text generation timed out after {req_timeout:.1f}s."
            ) from exc
        except httpx.RequestError as exc:
            raise VLMUnavailableError(
                f"Failed to reach local llama-server at {self.config.base_url}: {exc}"
            ) from exc
        if resp.status_code >= 500:
            raise VLMUnavailableError(
                f"llama-server returned HTTP {resp.status_code}: {resp.text[:200]}"
            )
        if resp.status_code >= 400:
            raise VLMClientError(
                f"llama-server rejected request HTTP {resp.status_code}: "
                f"{resp.text[:200]}"
            )
        try:
            body = resp.json()
        except ValueError as exc:
            raise VLMOutputParseError("llama-server returned non-JSON HTTP body.") from exc
        text = _extract_message_text(body)
        # Strip Qwen thinking tags if emitted.
        text = re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
        return text

    def complete_json(
        self,
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes | None = None,
        image_mime: str = "image/png",
        timeout_seconds: float | None = None,
        max_tokens: int | None = None,
    ) -> dict[str, Any]:
        """Convenience wrapper returning the parsed JSON dictionary directly."""
        return self.infer_vision_json(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            image_bytes=image_bytes,
            image_mime=image_mime,
            timeout_seconds=timeout_seconds,
            max_tokens=max_tokens,
        ).parsed

    def infer_typed(
        self,
        schema_model: type[TModel],
        system_prompt: str,
        user_prompt: str,
        image_bytes: bytes | None = None,
        image_mime: str = "image/png",
        timeout_seconds: float | None = None,
        max_tokens: int | None = None,
    ) -> tuple[TModel, VLMCompletionResult]:
        """Run local VLM inference and validate JSON output into schema_model."""
        result = self.infer_vision_json(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            image_bytes=image_bytes,
            image_mime=image_mime,
            timeout_seconds=timeout_seconds,
            max_tokens=max_tokens,
        )
        try:
            model_obj = schema_model.model_validate(result.parsed)
        except ValidationError as exc:
            raise VLMOutputParseError(
                f"VLM JSON failed {schema_model.__name__} validation: {exc}"
            ) from exc
        return model_obj, result


class LlamaServerRunner:
    """Process manager for starting and stopping local llama-server safely."""

    def __init__(self, config: VLMConfig | None = None) -> None:
        self.config = config or VLMConfig()
        self._process: subprocess.Popen[str] | None = None

    def resolve_binary(self) -> Path:
        """Find llama-server binary from config, PATH, or .taskdive/bin/llama."""
        if self.config.llama_server_bin and self.config.llama_server_bin.is_file():
            return self.config.llama_server_bin

        in_path = shutil.which("llama-server")
        if in_path:
            return Path(in_path)

        exe_name = (
            "llama-server.exe" if platform.system() == "Windows" else "llama-server"
        )
        local_root = Path(".taskdive/bin/llama")
        if local_root.is_dir():
            for candidate in local_root.rglob(exe_name):
                if candidate.is_file():
                    return candidate

        raise FileNotFoundError(
            "llama-server binary not found. Run 'python scripts/setup_laptop.py "
            "--install-llama' or configure VLMConfig.llama_server_bin."
        )

    def build_command(self, binary: Path | None = None) -> list[str]:
        """Construct loopback-bound llama-server CLI command arguments."""
        exe = binary if binary is not None else self.resolve_binary()
        cmd = [
            str(exe),
            "-m",
            str(self.config.model_path),
            "--mmproj",
            str(self.config.mmproj_path),
            "--host",
            self.config.host,
            "--port",
            str(self.config.port),
            "-c",
            str(self.config.context_length),
            "-ngl",
            str(self.config.gpu_layers),
        ]
        if self.config.batch_size is not None:
            cmd.extend(["-b", str(self.config.batch_size)])
        if self.config.ubatch_size is not None:
            cmd.extend(["-ub", str(self.config.ubatch_size)])
        if self.config.flash_attn is not None:
            cmd.extend(["-fa", self.config.flash_attn])
        if self.config.kv_cache_type is not None:
            cmd.extend(["-ctk", self.config.kv_cache_type, "-ctv", self.config.kv_cache_type])
        if self.config.parallel_slots is not None:
            cmd.extend(["-np", str(self.config.parallel_slots)])
        if self.config.threads is not None:
            cmd.extend(["-t", str(self.config.threads)])
        if self.config.repeat_penalty is not None:
            cmd.extend(["--repeat-penalty", f"{self.config.repeat_penalty:.2f}"])
        return cmd

    def start(self, wait_ready: bool = True, timeout_seconds: float = 30.0) -> None:
        """Start local llama-server subprocess and optionally wait for /health."""
        if self._process is not None and self._process.poll() is None:
            return
        if not self.config.model_path.is_file():
            raise FileNotFoundError(
                f"Model weights not found at {self.config.model_path}"
            )
        if not self.config.mmproj_path.is_file():
            raise FileNotFoundError(
                f"Vision projector not found at {self.config.mmproj_path}"
            )

        cmd = self.build_command()
        env = dict(os.environ)
        env.pop("HTTP_PROXY", None)
        env.pop("HTTPS_PROXY", None)
        self._process = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            # A tray launch has no console or reader to drain a full log pipe.
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            text=True,
            env=env,
        )
        if wait_ready:
            with LlamaServerClient(self.config) as client:
                client.wait_until_ready(timeout_seconds=timeout_seconds)

    def stop(self, timeout_seconds: float = 5.0) -> None:
        """Terminate running llama-server subprocess gracefully."""
        if self._process is None:
            return
        if self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait(timeout=2.0)
        self._process = None
