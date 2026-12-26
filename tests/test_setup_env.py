"""Unit tests for cross-laptop setup and backend selection helpers."""

from __future__ import annotations

from scripts import setup_laptop


def test_detect_host_profile_prefers_cuda_and_q8_for_4gb_vram(monkeypatch) -> None:
    monkeypatch.setattr(setup_laptop, "query_nvidia_vram_mb", lambda: 4096)
    monkeypatch.setattr(setup_laptop, "has_vulkan_runtime", lambda: True)

    profile = setup_laptop.detect_host_profile()
    assert profile.backend == "cuda"
    assert profile.recommended_mmproj == "q8"


def test_detect_host_profile_selects_f16_for_high_vram(monkeypatch) -> None:
    monkeypatch.setattr(setup_laptop, "query_nvidia_vram_mb", lambda: 8192)
    monkeypatch.setattr(setup_laptop, "has_vulkan_runtime", lambda: True)

    profile = setup_laptop.detect_host_profile()
    assert profile.backend == "cuda"
    assert profile.recommended_mmproj == "f16"


def test_detect_host_profile_falls_back_to_vulkan_and_cpu(monkeypatch) -> None:
    monkeypatch.setattr(setup_laptop, "query_nvidia_vram_mb", lambda: None)
    monkeypatch.setattr(setup_laptop, "has_vulkan_runtime", lambda: True)
    vulkan_profile = setup_laptop.detect_host_profile()
    assert vulkan_profile.backend == "vulkan"
    assert vulkan_profile.recommended_mmproj == "q8"

    monkeypatch.setattr(setup_laptop, "has_vulkan_runtime", lambda: False)
    cpu_profile = setup_laptop.detect_host_profile()
    assert cpu_profile.backend == "cpu"


def test_select_llama_asset_names_matches_backend() -> None:
    assert setup_laptop.select_llama_asset_names("b13718", "cuda") == [
        "llama-b13718-bin-win-cuda-12.4-x64.zip",
        "cudart-llama-bin-win-cuda-12.4-x64.zip",
    ]
    assert setup_laptop.select_llama_asset_names("b13718", "vulkan") == [
        "llama-b13718-bin-win-vulkan-x64.zip"
    ]
    assert setup_laptop.select_llama_asset_names("b13718", "cpu") == [
        "llama-b13718-bin-win-cpu-x64.zip"
    ]


def test_resolve_hud_vlm_config_adapts_to_teammate_hardware(monkeypatch) -> None:
    from taskdive.hud import live as hud_live

    monkeypatch.setattr(hud_live, "_query_nvidia_vram_mb", lambda: 4096)
    cuda_cfg = hud_live.resolve_hud_vlm_config()
    assert cuda_cfg.gpu_layers == 99
    assert cuda_cfg.timeout_seconds == 35.0

    monkeypatch.setattr(hud_live, "_query_nvidia_vram_mb", lambda: None)
    monkeypatch.setattr(hud_live, "_has_vulkan_runtime", lambda: True)
    vulkan_cfg = hud_live.resolve_hud_vlm_config()
    assert vulkan_cfg.gpu_layers == 99
    assert vulkan_cfg.timeout_seconds == 60.0

    monkeypatch.setattr(hud_live, "_has_vulkan_runtime", lambda: False)
    cpu_cfg = hud_live.resolve_hud_vlm_config()
    assert cpu_cfg.gpu_layers == 0
    assert cpu_cfg.timeout_seconds == 90.0
