# TaskDive VLM Prompt & ROI Coordinate-Grid Specification

This specification defines how TaskDive's Tier-2 vision path encodes cropped desktop Regions of Interest (ROIs) and prompts the local `Qwen3-VL-4B-Instruct` server (`127.0.0.1`).

---

## 1. ROI Cropping & Coordinate Grid (`taskdive/graph/roi_grid.py`)

1. **Tight ROI Bounds:** Rather than sending full desktop frames, `compute_roi_crop_box()` builds a padded crop around candidate regions (`padding_px = 96` default) clamped to the screen and capped at `max_roi_crop_px = 1024` (matching `budget.json`).
2. **Coordinate Grid Overlay:** `encode_roi_with_grid()` overlays an `8x8` semi-transparent coordinate grid labeled `A1` through `H8` (columns `A..H`, rows `1..8`) and encodes the tile as PNG bytes.
3. **Normalized `[0, 1000]` Return Coordinates:** The VLM reports `bbox_1000 = [x1, y1, x2, y2]` inside `[0, 1000]` relative to the cropped image (plus `grid_cell` fallback). `normalized_box_to_screen()` translates normalized boxes accurately back into desktop screen pixels regardless of crop scale or display DPI.

---

## 2. Prompt Templates (`taskdive/graph/prompts.py`)

All prompts request strict JSON objects paired with `response_format={"type": "json_object"}`:

| Prompt Builder | Purpose | Key Invariants |
| :--- | :--- | :--- |
| `build_grounding_prompt` | Tier-2 ROI control localization | Outputs `found`, `label`, `control_type`, `bbox_1000`, `grid_cell`, `confidence`, `reason` |
| `build_planning_prompt` | Natural language to action graph | Preserves PII placeholders (`[EMAIL_1]`, `[CARD_LAST4]`) verbatim; assigns `SAFE_READ` / `REVERSIBLE_UI` / `EXTERNAL_COMMIT` |
| `build_recovery_prompt` | Compact blocker classification & healing | Classifies strictly into `MODAL_POPUP`, `SPINNER_WAIT`, `FOCUS_LOSS`, `LAYOUT_SHIFT`, or `UNKNOWN`; supports single-shot `bbox_1000` & `wait_ms` inside an adaptive ROI grid |

---

## 3. Adaptive Recovery Crops & Retry Latency Tuning (`taskdive/graph/roi_grid.py`)

`compute_adaptive_recovery_crop()` selects blocker-specific crop padding and grid granularity via `RECOVERY_CROP_PROFILES` to minimize local VLM vision tokens while widening gently on `retry_attempt > 1`:

| Blocker Class | Base Padding | Max Encoded Side | Grid |
| :--- | :---: | :---: | :---: |
| `SPINNER_WAIT` | `72 px` | `512 px` | `4x4` |
| `FOCUS_LOSS` | `128 px` | `640 px` | `6x6` |
| `MODAL_POPUP` | `160 px` | `768 px` | `6x6` |
| `LAYOUT_SHIFT` | `192 px` | `896 px` | `8x8` |
| `UNKNOWN` | `144 px` | `768 px` | `6x6` |

- `BlockerClassifier` defaults to `compact=True` prompts paired with `max_tokens=160` so recovery decisions finish within tight local latency budgets without redundant grounding round-trips.

---

## 4. `llama-server` Inference Tuning Presets (`taskdive/config.py`)

`VLMConfig.for_preset()` pairs `Qwen3VL-4B-Instruct-Q4_K_M.gguf` with memory-bounded context, KV quantization (`-ctk q8_0 -ctv q8_0`), Flash Attention (`-fa`), single-slot concurrency (`-np 1`), and repetition dampening (`repeat_penalty=1.08`, `presence_penalty=0.15`):

| Preset | mmproj Quant | Context (`-c`) | ROI Cap | Batch / uBatch | Notes |
| :--- | :---: | :---: | :---: | :---: | :--- |
| `low_vram` | `Q8_0` | `4096` | `768 px` | `512 / 256` | Fits <= 4 GB discrete GPUs cleanly |
| `balanced` | `Q8_0` | `4096` | `896 px` | `512 / 256` | Default local GPU/iGPU latency balance |
| `high_vram` | `F16` | `6144` | `1024 px` | `1024 / 512` | Maximum vision fidelity within `budget.json` cap |
| `cpu` | `Q8_0` | `2048` | `640 px` | `256 / 128` | `-ngl 0 -fa off` fallback without discrete GPU |
