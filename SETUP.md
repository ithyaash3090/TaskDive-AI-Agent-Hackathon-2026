# TaskDive — Cross-Laptop Setup Guide

Every contributor laptop can initialize the Python stack, local `llama-server` runtime, and `Qwen3-VL-4B-Instruct` quantized GGUF weights locally under `.taskdive/` (gitignored, 0 KB cloud egress at runtime).

---

## 1. Quick Start (One Command)

Run inside your Python 3.11+ environment (or virtual environment):

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python scripts/setup_laptop.py --all --dev
```

What `--all --dev` does automatically:
1. Installs core libraries from [requirements.txt](requirements.txt) plus dev/CI tools (`pytest`, `ruff`, `pyyaml`) from [requirements-dev.txt](requirements-dev.txt).
2. Auto-detects the best local `llama.cpp` backend for your laptop and installs `llama-server` into `.taskdive/bin/llama/`:
   - **NVIDIA CUDA GPU:** Downloads official Windows CUDA 12.4 `llama.cpp` + CUDA runtime bundle (`cudart`).
   - **AMD / Intel iGPU (Vulkan):** Downloads the lightweight Windows Vulkan `llama.cpp` bundle.
   - **CPU-Only Fallback:** Downloads the Windows CPU `llama.cpp` bundle.
3. Downloads **`Qwen3VL-4B-Instruct-Q4_K_M.gguf`** (~2.33 GB) and the matching vision projector (`mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf` ~0.42 GB for <= 4 GB VRAM / shared memory, or `mmproj-Qwen3VL-4B-Instruct-F16.gguf` ~0.78 GB for >= 6 GB VRAM) from Hugging Face (`Qwen/Qwen3-VL-4B-Instruct-GGUF`) into `.taskdive/models/`.
4. Downloads `qwen2.5-3b-instruct-q4_k_m.gguf` (about 2.1 GB) for Windows Spotlight from `Qwen/Qwen2.5-3B-Instruct-GGUF`. To add it to an existing installation, run `python scripts/setup_laptop.py --download-nlp`.

For **Ctrl+Space** from any app, run `.\scripts\spotlight.ps1 -Install` in PowerShell from the repository root. This starts Spotlight in the Windows tray and adds a shortcut to your account's Startup folder. Run `.\scripts\spotlight.ps1 -Remove` to disable sign-in launch and choose **Quit TaskDive** in the tray to stop it now.

For a single foreground session, run `python -m taskdive.hud` for [live Windows control](docs/native-hud.md). On the first command Spotlight starts or reuses a CPU-only `llama-server` for the 3B model on `127.0.0.1:8081`. It stays available after Spotlight closes. The vision server on port 8080 can run independently.

---

## 2. Targeted Setup Commands

If a contributor only needs Python UI/backend dependencies (e.g., working on HUD or FastAPI Studio with mocked VLM fixtures):

```powershell
pip install -r requirements-dev.txt
```

Force a specific backend or `mmproj` precision manually:

```powershell
python scripts/setup_laptop.py --install-llama --backend vulkan
python scripts/setup_laptop.py --download-model --mmproj q8
python scripts/setup_laptop.py --check
```

---

## 3. Starting Local `llama-server` (`127.0.0.1`)

Run `python scripts/setup_laptop.py --check` to print the exact command for your laptop, for example:

```powershell
.\.taskdive\bin\llama\llama-server.exe `
  -m .\.taskdive\models\Qwen3VL-4B-Instruct-Q4_K_M.gguf `
  --mmproj .\.taskdive\models\mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf `
  --host 127.0.0.1 --port 8080 -c 4096 -ngl 99 `
  -fa on -ctk q8_0 -ctv q8_0 -b 512 -ub 256 -np 1 --repeat-penalty 1.08
```

> Use `-ngl 0 -c 2048 -fa off` for CPU-only execution, or `VLMConfig.for_preset(...)` (`low_vram`, `balanced`, `high_vram`, `cpu`) in Python. Always bind `--host 127.0.0.1` to preserve TaskDive's `0 KB Cloud Egress` boundary.
