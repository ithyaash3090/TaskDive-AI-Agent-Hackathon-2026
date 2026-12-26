"""Shared configuration schemas for TaskDive local agents and storage."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field, field_validator

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})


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
