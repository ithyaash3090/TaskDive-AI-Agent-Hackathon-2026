"""Shared configuration schemas for TaskDive local agents and storage."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_validator

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})
KV_CACHE_TYPES = frozenset(
    {"f32", "f16", "bf16", "f8_e4m3", "q8_0", "q4_0", "q4_1", "iq4_nl"}
)
FLASH_ATTN_MODES = frozenset({"on", "off", "auto"})

VLM_TUNING_PRESETS: dict[str, dict[str, Any]] = {
    "low_vram": {
        "mmproj_path": Path(".taskdive/models/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf"),
        "context_length": 4096,
        "gpu_layers": 99,
        "max_roi_crop_px": 768,
        "temperature": 0.05,
        "max_tokens": 256,
        "batch_size": 512,
        "ubatch_size": 256,
        "flash_attn": "on",
        "kv_cache_type": "q8_0",
        "parallel_slots": 1,
        "top_p": 0.9,
        "repeat_penalty": 1.08,
        "presence_penalty": 0.15,
    },
    "balanced": {
        "mmproj_path": Path(".taskdive/models/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf"),
        "context_length": 4096,
        "gpu_layers": 99,
        "max_roi_crop_px": 896,
        "temperature": 0.05,
        "max_tokens": 320,
        "batch_size": 512,
        "ubatch_size": 256,
        "flash_attn": "on",
        "kv_cache_type": "q8_0",
        "parallel_slots": 1,
        "top_p": 0.9,
        "repeat_penalty": 1.08,
        "presence_penalty": 0.15,
    },
    "high_vram": {
        "mmproj_path": Path(".taskdive/models/mmproj-Qwen3VL-4B-Instruct-F16.gguf"),
        "context_length": 6144,
        "gpu_layers": 99,
        "max_roi_crop_px": 1024,
        "temperature": 0.05,
        "max_tokens": 384,
        "batch_size": 1024,
        "ubatch_size": 512,
        "flash_attn": "on",
        "kv_cache_type": "q8_0",
        "parallel_slots": 1,
        "top_p": 0.9,
        "repeat_penalty": 1.08,
        "presence_penalty": 0.15,
    },
    "cpu": {
        "mmproj_path": Path(".taskdive/models/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf"),
        "context_length": 2048,
        "gpu_layers": 0,
        "max_roi_crop_px": 640,
        "temperature": 0.05,
        "max_tokens": 256,
        "batch_size": 256,
        "ubatch_size": 128,
        "flash_attn": "off",
        "kv_cache_type": "q8_0",
        "parallel_slots": 1,
        "top_p": 0.9,
        "repeat_penalty": 1.08,
        "presence_penalty": 0.15,
    },
}


def recommend_vlm_preset(
    backend: str = "auto", vram_mb: int | None = None
) -> str:
    """Choose the fastest safe Qwen3-VL tuning preset for the host hardware."""
    norm = backend.strip().lower()
    if norm == "cpu":
        return "cpu"
    if vram_mb is not None:
        if vram_mb >= 6000:
            return "high_vram"
        if vram_mb <= 4500:
            return "low_vram"
    return "balanced"


class VLMConfig(BaseModel):
    """Configuration for the local loopback llama-server VLM runtime."""

    host: str = Field(default="127.0.0.1")
    port: int = Field(default=8080, ge=1, le=65535)
    model_path: Path = Field(
        default=Path(".taskdive/models/Qwen3VL-4B-Instruct-Q4_K_M.gguf")
    )
    mmproj_path: Path = Field(
        default=Path(".taskdive/models/mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf")
    )
    llama_server_bin: Path | None = Field(default=None)
    context_length: int = Field(default=4096, ge=512, le=32768)
    gpu_layers: int = Field(default=99, ge=0)
    timeout_seconds: float = Field(default=15.0, gt=0.0, le=120.0)
    max_roi_crop_px: int = Field(default=1024, ge=64, le=1280)
    temperature: float = Field(default=0.1, ge=0.0, le=2.0)
    max_tokens: int = Field(default=512, ge=32, le=4096)
    batch_size: int | None = Field(default=None, ge=64, le=2048)
    ubatch_size: int | None = Field(default=None, ge=32, le=1024)
    flash_attn: str | None = Field(default=None)
    kv_cache_type: str | None = Field(default=None)
    parallel_slots: int | None = Field(default=None, ge=1, le=4)
    threads: int | None = Field(default=None, ge=1, le=64)
    top_p: float | None = Field(default=None, gt=0.0, le=1.0)
    repeat_penalty: float | None = Field(default=None, ge=1.0, le=2.0)
    presence_penalty: float | None = Field(default=None, ge=0.0, le=2.0)

    @field_validator("host")
    @classmethod
    def validate_loopback_host(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in LOOPBACK_HOSTS:
            raise ValueError(
                f"VLM host '{value}' rejected: only loopback addresses are permitted "
                "to enforce 0 KB Cloud Egress."
            )
        return normalized

    @field_validator("flash_attn")
    @classmethod
    def validate_flash_attn(cls, value: str | None) -> str | None:
        if value is None:
            return None
        norm = value.strip().lower()
        if norm not in FLASH_ATTN_MODES:
            raise ValueError(
                f"Unsupported flash_attn '{value}'; choose from {sorted(FLASH_ATTN_MODES)}."
            )
        return norm

    @field_validator("kv_cache_type")
    @classmethod
    def validate_kv_cache_type(cls, value: str | None) -> str | None:
        if value is None:
            return None
        norm = value.strip().lower()
        if norm not in KV_CACHE_TYPES:
            raise ValueError(
                f"Unsupported kv_cache_type '{value}'; choose from {sorted(KV_CACHE_TYPES)}."
            )
        return norm

    @classmethod
    def for_preset(cls, preset: str = "balanced", **overrides: Any) -> VLMConfig:
        """Build a latency-tuned VLMConfig preset within repo ROI/context SLOs."""
        key = preset.strip().lower()
        if key not in VLM_TUNING_PRESETS:
            raise ValueError(
                f"Unknown VLM preset '{preset}'. Expected one of: "
                f"{', '.join(VLM_TUNING_PRESETS)}."
            )
        merged = {**VLM_TUNING_PRESETS[key], **overrides}
        return cls(**merged)

    @property
    def base_url(self) -> str:
        """Return loopback HTTP base URL for local llama-server."""
        host = "[::1]" if self.host == "::1" else self.host
        return f"http://{host}:{self.port}"


class PrivacyConfig(BaseModel):
    """Configuration for offline PII detection, visual masking, and token vault."""

    enable_ocr: bool = True
    enable_regex_ner: bool = True
    mask_color_rgb: tuple[int, int, int] = (23, 29, 48)
    retain_raw_in_ram_only: bool = True
    token_categories: tuple[str, ...] = (
        "EMAIL",
        "CARD",
        "INVOICE_ID",
        "PHONE",
        "SSN",
        "ACCOUNT",
    )


class GuardConfig(BaseModel):
    """Configuration for policy classification, HITL approval, and egress monitor."""

    require_hitl_for_commit: bool = True
    allow_inline_edit: bool = True
    reapprove_on_target_or_payload_edit: bool = True
    enforce_zero_egress: bool = True


class StorageConfig(BaseModel):
    """Local filesystem paths for audit SQLite storage and replay traces."""

    data_dir: Path = Field(default=Path(".taskdive"))
    sqlite_path: Path = Field(default=Path(".taskdive/taskdive.sqlite3"))
    traces_dir: Path = Field(default=Path(".taskdive/traces"))


class BudgetSLOs(BaseModel):
    """Repository SLO ceilings loaded from budget.json."""

    max_cloud_egress_kb: int = Field(default=0, ge=0, le=0)
    tier1_uia_max_ms: float = Field(default=25.0, gt=0.0, le=50.0)
    tier2_vlm_crop_max_ms: float = Field(default=4500.0, gt=0.0, le=5000.0)
    max_roi_crop_px: int = Field(default=1024, ge=64, le=1280)


class TaskDiveConfig(BaseModel):
    """Top-level runtime configuration for all TaskDive local agents."""

    vlm: VLMConfig = Field(default_factory=VLMConfig)
    privacy: PrivacyConfig = Field(default_factory=PrivacyConfig)
    guard: GuardConfig = Field(default_factory=GuardConfig)
    storage: StorageConfig = Field(default_factory=StorageConfig)
    budget: BudgetSLOs = Field(default_factory=BudgetSLOs)

    @classmethod
    def load_budget(cls, budget_path: Path = Path("budget.json")) -> BudgetSLOs:
        """Load SLO ceilings from budget.json if present, else return defaults."""
        if not budget_path.is_file():
            return BudgetSLOs()
        data = json.loads(budget_path.read_text(encoding="utf-8"))
        return BudgetSLOs.model_validate(data)
