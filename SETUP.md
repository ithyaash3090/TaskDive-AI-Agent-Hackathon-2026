# TaskDive — Cross-Laptop Setup Guide

## Spotlight on another Windows laptop

1. Use Windows x64 with Python 3.12 x64. Extract the project into a writable folder. Quit an older TaskDive instance from its tray menu before updating. Each PC needs its own virtual environment.
2. Double-click **Setup-Spotlight.cmd** from the extracted folder. Leave the console open. The first run uses the internet to install dependencies, the CPU version of llama-server, Qwen2.5-Instruct 3B, Qwen3-VL 4B and its vision projector (about 5.1–5.4 GB of model files). Rerun after an interrupted download to resume. A verified model already in `.taskdive/models/` is reused.
3. Wait for four **PASS** lines and the readiness message. These test the planner without clicking or typing on the desktop. The launcher starts Hybrid AI now and registers a per-user shortcut for future Windows sign-ins. Press **Ctrl+Space**, then type `Could you pull up Notepad for me?` and press **Enter**. Leave the target window visible while it works.

The app trains a small classifier from the included English examples and uses the 3B model on `127.0.0.1:8081`. Each computer does this locally. You can copy the verified `.taskdive/models/qwen2.5-3b-instruct-q4_k_m.gguf` to the same location on another authorized PC before setup to save bandwidth. Keep the Python environment and server process local to each machine.

The default installer verifies both models and the projector before enabling hybrid mode. For a consistent 3B-only session, quit the tray instance and run `.\.venv\Scripts\python.exe -m taskdive.hud --desktop`. The window should say **Local desktop · Qwen 3B**.

To check an installation again, open PowerShell in the extracted folder and run

```powershell
.\.venv\Scripts\python.exe scripts\setup_spotlight.py --check
```

| Symptom | What to check |
| --- | --- |
| A simulation or a different agent opens | Use `.\.venv\Scripts\python.exe -m taskdive.hud --desktop` after quitting the tray instance. The `--live` flag selects the separate 4B agent on port 8080. |
| A model is missing or damaged | Model files are excluded from Git. Rerun setup. If a checksum fails, move the indicated file out of `.taskdive/models` and rerun. |
| Port 8081 has the wrong model | Check which program owns the port. Quit the conflicting server if it is yours, then repeat the check. |
| All four examples pass but a command fails | Try one supported action with an explicit app name. Check that the app is installed, visible and running at the same Windows privilege level as Spotlight. Pin its icon to the taskbar if the executable cannot be found. Menu commands currently use English labels. |
| Ctrl+Space is taken | Use a foreground session with `--desktop --no-hotkey`. |

## Automatic updates

**Existing laptops** need the updated installer once. Quit the old tray instance, update the checkout or download the current ZIP, then run `Setup-Spotlight.cmd` from the folder you intend to keep. If changing folders, run `.\scripts\spotlight.ps1 -Remove` in the old folder first. Each Windows user installs independently. Administrator access and Git are unnecessary.

**What updates**. The tray launcher checks the official GitHub repository at launch and every five minutes for the latest successful push to `main` in the integration workflow. It downloads the matching commit over HTTPS, stages the TaskDive Python package and its intent data under `.taskdive/spotlight/`, and checks the local models and imports. These updates run code published by this repository's maintainers. They leave your working files untouched. New dependencies, launcher changes or new GGUF files can require a fresh setup.

**When it switches**. Hide the bar and finish any pending command or approval. Once the input is empty, Spotlight restarts briefly to apply the update. Hover over the tray icon to see the revision. If the update cannot start, the previous version is retried. Offline laptops continue using the cached or bundled controller. See `.taskdive/spotlight/updates.log` for status.

**Network access**. Only the separate update check contacts GitHub during normal tray use. It sends no screenshots, commands, model inputs or traces. Both inference servers stay on loopback. To pause checks, create an empty `.taskdive/spotlight/offline` file. Remove that file to resume. To install without starting the tray or adding a shortcut, run `.\Setup-Spotlight.cmd --no-startup`. To disable an existing shortcut, use `.\scripts\spotlight.ps1 -Remove` and select **Quit TaskDive**.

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

On Windows, full setup starts the hybrid tray and installs the shortcut by default. To restore the shortcut manually, run `.\scripts\spotlight.ps1 -Install` in PowerShell from the repository root. This starts Spotlight in the Windows tray and adds a shortcut to your account's Startup folder. Run `.\scripts\spotlight.ps1 -Remove` to disable sign-in launch and choose **Quit TaskDive** in the tray to stop it now.

For a single foreground 3B session, run `python -m taskdive.hud --desktop` for [live Windows control](docs/native-hud.md). On the first command Spotlight starts or reuses a CPU-only `llama-server` for the 3B model on `127.0.0.1:8081`. It stays available after Spotlight closes. The vision server on port 8080 can run independently.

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
