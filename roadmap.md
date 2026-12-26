# TaskDive — 5-Phase Execution Roadmap

> **Project:** TaskDive — Zero-Egress Hybrid Desktop Agent (`TaskDive-AI-Agent-Hackathon-2026`)  
> **Execution Model:** Phase-Based Delivery (Phases 1–5 + Optional Post-Phase 5 Extras)  
> **Repository Workflow:** PR-Gated Development into `main` (3 PR CI Checks + 1 Merge-to-`main` CI Check)

---

## Team Roles & Ownership

| Member | Role | Core Ownership Areas |
| :--- | :--- | :--- |
| **Ithyaash** | **Team Lead & AI / Model Architect** | Local VLM & model runtime (`llama-server`, `Qwen3-VL-4B-Instruct`), Tier-2 cropped ROI vision grounding, Cross-Modal Anchor Fusion, Planner & Recovery AI orchestration, latency/quantization tuning, architecture & final PR review |
| **Pranav** | **UI/UX Lead & Frontend Designer** | Complete UI/UX design system, `Ctrl+Space` Spotlight HUD UX, AR target highlight overlay, HITL Approval Pill interaction design, FastAPI Workflow Studio (`/workflows`), Audit Inspector (`/audit`), and Hosted Judge Sandbox Replay (`/sandbox`) UX |
| **Mithun** | **Systems & Backend Engineer** | DPI-aware screen capture (`mss` / OpenCV), offline PII Enclave & in-memory token vault, Tier-1 Windows UIA accessibility graph, Policy Guard & `0 KB Cloud Egress` monitor, OS kinematics executor, ROI-SSIM verifier, SQLite memory ledger, FastAPI backend APIs, trace exporter & test/CI suites |
| **Prithiv** | **UI Designer** | Design system styling tokens, HUD state badges & visual assets, web portal component templates, Studio & Audit UI controls, Sandbox Replay playback widgets, and cross-view UI responsiveness & visual polish |

---

## Branching, Pull Request & CI Gate Policy

All work progresses phase by phase via feature branches merged into `main` through Pull Requests.

### Pull Request CI Checks (3 Required Checks)

Every Pull Request targeting `main` automatically runs **3 CI checks**:

1. **`CI Quality & Lint`** ([pr-quality.yml](.github/workflows/pr-quality.yml))
   - Verifies Python syntax, `ruff` lint & formatting checks (once Python modules are present), JSON/YAML validity, absence of debug hooks (`breakpoint()`, `pdb`), and merge-conflict marker hygiene.
2. **`Unit Tests & Zero-Egress Guard`** ([pr-tests-egress.yml](.github/workflows/pr-tests-egress.yml))
   - Runs `pytest` unit test suites under `tests/` and executes an AST-based Zero-Egress static guard over `taskdive/` to block external cloud AI SDKs or non-loopback network endpoints.
3. **`PR Size & Latency-Resource Budget`** ([pr-budget.yml](.github/workflows/pr-budget.yml))
   - Enforces phase-scoped PR diff size bounds (files changed & lines changed), blocks accidental commits of model weights or large binaries (`*.gguf`, `*.bin`, `*.safetensors`, `*.pt`, >5 MB assets), and validates declared latency/resource SLO budgets (`budget.json` when configured).

### Merge-into-`main` CI Check (1 Post-Merge Check)

Every merge into `main` triggers **1 repository-wide verification check**:

4. **`Merge-to-Main Integration & Build`** ([main-integration.yml](.github/workflows/main-integration.yml))
   - Executes full-repo lint, complete unit + integration test suites, full-codebase Zero-Egress AST verification, asset/budget compliance verification, and FastAPI application smoke checks before tagging a phase complete.

---

## Phase Overview

```mermaid
flowchart LR
    P1["Phase 1<br/>Foundation, Design System & Privacy Enclave"] --> P2["Phase 2<br/>Hybrid Grounding Graph & Core HUD"]
    P2 --> P3["Phase 3<br/>Policy Guard, HITL Pill & OS Executor"]
    P3 --> P4["Phase 4<br/>ROI-SSIM Verifier, Recovery & Audit Studio"]
    P4 --> P5["Phase 5<br/>Hosted Judge Sandbox, Tuning & Release"]
    P5 --> P6["Post-Phase 5<br/>Optional Extra Features"]
```

---

## Phase 1: Foundation, Design System & Privacy Enclave

**Phase Goal:** Establish repository contracts, local `llama-server` model integration, the offline PII Enclave with in-memory tokenization, and the complete UI/UX design system and wireframes.

### Ithyaash — Team Lead & AI / Model Architect
- [x] Scaffold core package layout (`taskdive/`, `web/`, `tests/`), typed event-bus message contracts, and shared configuration schemas.
- [x] Integrate local `llama-server` runtime wrapper for `Qwen3-VL-4B-Instruct` on `127.0.0.1` with health-check, timeout, and structured JSON output parsing.
- [x] Author VLM prompt templates and ROI coordinate-grid encoding specs for cropped UI grounding; lead Phase 1 PR reviews. [VLM & ROI spec](docs/vlm-roi-spec.md)

### Pranav — UI/UX Lead & Frontend Designer
- [x] Define the TaskDive UI/UX design system (color palette, typography, elevation tokens, HUD translucency, and risk-tier visual language). [Design guide](docs/design-system.md)
- [x] Create interactive wireframes and state flows for the `Ctrl+Space` Spotlight HUD, AR bounding-box overlay, and HITL Approval Pill. [HUD walkthrough](docs/spotlight.md)
- [x] Design information architecture and page layouts for the FastAPI Studio (`/workflows`, `/audit`, and `/sandbox` Judge Replay). [Studio guide](docs/studio.md)

### Mithun — Systems & Backend Engineer
- [x] Implement DPI-aware desktop capture (`mss`) and tight ROI crop extraction utilities (`OpenCV`) in `taskdive/enclave/` and capture helpers.
- [x] Build the offline PII Enclave combining local OCR + regex/NER pattern detection, OpenCV visual redaction, and the ephemeral in-memory token vault (`[EMAIL_1]`, `[INVOICE_ID_1]`, `[CARD_LAST4]`).
- [x] Write Phase 1 unit tests for PII detection, reversible token vault round-trips, and capture cropping integrity.

### Prithiv — UI Designer
- [x] Create CSS/QSS design token variables, risk-tier badge styles, and icon/status asset pack aligned with the design system.
- [x] Build base Jinja2 HTML templates, navigation shell, and static asset scaffolding under `web/`.

**Phase 1 Exit Gate:** All Phase 1 PRs pass the 3 PR CI checks and clear `Merge-to-Main Integration & Build` on `main`.

---

## Phase 2: Hybrid Semantic-Visual Grounding & Core HUD

**Phase Goal:** Deliver the two-tier Hybrid UI Graph (fast Tier-1 UIA + cropped Tier-2 local VLM fallback) alongside the interactive `Ctrl+Space` Spotlight HUD and AR target overlay.

### Ithyaash — Team Lead & AI / Model Architect
- [x] Implement the Tier-2 Selective Cropped Vision Grounder (`taskdive/graph/`) routing unlabelled/canvas/legacy ROI tiles to local `Qwen3-VL-4B-Instruct`.
- [x] Build Cross-Modal Anchor Fusion storing resilient semantic + relative-offset anchors resilient to window moves, resizes, and DPI shifts.
- [x] Build the Planner Agent (`taskdive/agents/`) compiling natural-language commands into ordered action graphs over tokenized UI states.

### Pranav — UI/UX Lead & Frontend Designer
- [x] Build the `Ctrl+Space` Spotlight HUD (`taskdive/hud/`) featuring command input, live step breadcrumbs, and status indicator states. [Native HUD](docs/native-hud.md)
- [x] Implement the transparent click-through AR target highlight overlay rendering grounded bounding boxes and confidence badges on screen. [Overlay guide](docs/native-hud.md#target-overlay)
- [x] Design and prototype the live *Raw Frame vs. Token-Masked Frame* side-by-side preview widget for the HUD/Studio. [Frame comparison](docs/native-hud.md#frame-comparison)

### Mithun — Systems & Backend Engineer
- [x] Implement the Tier-1 Windows UIA Tree Builder (`uiautomation` + Win32/DWM window geometry) for ~15 ms deterministic native control resolution.
- [x] Wire the Hybrid Grounding Router connecting Tier-1 UIA fast-path lookups with automatic Tier-2 ROI crop escalation on unlabelled targets.
- [x] Add unit and mock-tree tests covering UIA resolution, relative-offset anchor invariance, and grounding latency budget assertions.

### Prithiv — UI Designer
- [x] Style Spotlight HUD visual states (listening, grounding, executing, interrupted) and smooth micro-transitions.
- [x] Implement reusable web UI cards, step timeline pills, and the `0 KB Cloud Egress` status badge component in `web/`.

**Phase 2 Exit Gate:** Hybrid Graph resolves both native UIA controls and cropped VLM targets locally, and all Phase 2 PRs pass CI into `main`.

---

## Phase 3: Policy Safety Guard, HITL Approval Pill & OS Executor

**Phase Goal:** Enforce deterministic risk gating (`SAFE_READ`, `REVERSIBLE_UI`, `EXTERNAL_COMMIT`), live `0 KB Cloud Egress` monitoring, keystroke-time token re-hydration, and interactive HITL pause/edit/approve controls.

### Ithyaash — Team Lead & AI / Model Architect
- [x] Integrate risk-tier annotations and plain-language action summaries into Planner step outputs for unambiguous HITL inspection.
- [x] Implement mid-flight `Esc` interrupt handling and live plan steering so aborted or edited steps re-plan cleanly from the current UI Graph.
- [x] Validate multi-step Planner + Policy Guard transitions across representative form-fill, ERP entry, and outbound commit scenarios.

### Pranav — UI/UX Lead & Frontend Designer
- [x] Design and implement the top-of-screen HITL Approval Pill HUD (`Enter` to approve, `Esc` to abort, `E` to edit payload inline). [Approval Pill](docs/native-hud.md#approval-pill)
- [x] Build the inline payload editing drawer inside the Approval Pill and link AR highlight focus directly to the queued `EXTERNAL_COMMIT` target. [Editing and target focus](docs/native-hud.md#editing-and-target-focus)
- [x] Design and build the Workflow Studio (`/workflows`) frontend view showing command composer, live execution queue, and HITL checkpoint cards. [Workflow console](docs/studio.md#workflow-console)

### Mithun — Systems & Backend Engineer
- [x] Implement the Action Risk Classifier and Policy Gate (`taskdive/guard/`) gating `SAFE_READ`, `REVERSIBLE_UI`, and `EXTERNAL_COMMIT` operations.
- [x] Implement the `0 KB Cloud Egress` socket telemetry monitor verifying zero non-loopback network traffic during agent runs.
- [x] Build the OS Kinematics Executor (`SendInput` / `PyAutoGUI`) with strictly keystroke-time token re-hydration from the in-memory vault plus unit tests.

### Prithiv — UI Designer
- [x] Style Approval Pill risk-tier visuals, keyboard shortcut keycaps (`Enter`, `Esc`, `E`), and inline edit validation indicators. [Approval Pill preview](docs/spotlight.md#approval-pill-preview)
- [x] Build Workflow Studio (`/workflows`) interactive table rows, filter controls, and execution status panels. [Workflow inspection](docs/studio.md#find-and-inspect-runs)

**Phase 3 Exit Gate:** Irreversible actions reliably pause at the Approval Pill, tokenized secrets re-hydrate only at keystroke execution, and Phase 3 clears `main` CI.

---

## Phase 4: ROI-SSIM State Verifier, Episodic Recovery & Audit Studio

**Phase Goal:** Replace brittle full-frame checks with ROI-scoped SSIM + UIA delta verification, persist episodic blocker recovery plans in SQLite, and ship the `/audit` and `/workflows` FastAPI portal.

### Ithyaash — Team Lead & AI / Model Architect
- [x] Implement the Blocker Classifier & Recovery Agent (`taskdive/agents/`) handling `MODAL_POPUP`, `SPINNER_WAIT`, `FOCUS_LOSS`, and `LAYOUT_SHIFT`.
- [x] Connect the complete closed-loop runtime (`Enclave -> Hybrid Graph -> Policy Guard -> Executor -> Verifier -> Recovery`) with deterministic retry bounds.
- [x] Optimize local VLM recovery prompts and fallback ROI crop padding to reduce retry latency on dynamic UIs.

### Pranav — UI/UX Lead & Frontend Designer
- [x] Design and implement the Audit Inspector UI (`/audit`) displaying step timelines, Tier-1 vs. Tier-2 routing badges, and recovery branches. [Audit walkthrough](docs/studio.md#audit-timeline)
- [x] Implement the interactive *Raw Frame ↔ Token-Masked Frame* inspection view and ROI-SSIM delta heatmap display inside `/audit`. [Frame inspection](docs/studio.md#inspect-frames)
- [x] Refine HUD status feedback for automatic blocker healing and deterministic recovery replays. [Recovery feedback](docs/native-hud.md#recovery-feedback)

### Mithun — Systems & Backend Engineer
- [x] Implement ROI-Scoped SSIM (`scikit-image`) + UIA Property Delta (`Name`, `Value`, `IsEnabled`, focus) state verification (`taskdive/agents/` / verifier).
- [x] Build the SQLite Audit Ledger & Episodic Visual Recovery Store (`taskdive/memory/`) caching `(app_signature, blocker_class) -> recovery_plan`.
- [x] Implement FastAPI backend routes (`/workflows`, `/audit`, telemetry JSON APIs) under `web/` and unit tests for SSIM tolerances and SQLite recovery hits.

### Prithiv — UI Designer
- [ ] Implement Audit Inspector UI filter bars, latency/egress telemetry summary cards, and expandable JSON/step detail drawers.
- [ ] Polish visual consistency, contrast, and responsive layouts across HUD notifications and Studio/Audit pages.

**Phase 4 Exit Gate:** Repeat blocker encounters heal deterministically from SQLite episodic memory, `/workflows` and `/audit` render live runs, and Phase 4 clears `main` CI.

---

## Phase 5: Hosted Judge Sandbox Replay, End-to-End Integration & Release

**Phase Goal:** Package scrubbed execution traces into the browser-accessible Hosted Interactive Judge Sandbox (`/sandbox`), tune local VLM latency, validate end-to-end desktop workflows, and ship the release on `main`.

### Ithyaash — Team Lead & AI / Model Architect
- [x] Tune `Qwen3-VL-4B-Instruct` `llama-server` inference parameters (quantization settings, context bounds, ROI dimensions) for crisp local step speed.
- [x] Record and verify canonical end-to-end multi-app traces (*Invoice PDF → Legacy ERP Entry*, *Spreadsheet Reconciliation*, *Window Tiling + Summary Draft*).
- [x] Lead final end-to-end integration validation, cross-check all `0 KB Cloud Egress` and safety invariants, and approve the final release PR into `main`.

### Pranav — UI/UX Lead & Frontend Designer
- [x] Design and implement the Hosted Interactive Judge Sandbox Replay UI (`/sandbox`) with step-by-step scrubbing and AR/UIA/VLM grounding overlays. [Replay guide](docs/studio.md#trace-navigation)
- [x] Build the interactive *Raw Frame ↔ Token-Masked Frame* Before/After PII Redaction Diff Slider and ROI impact dashboard (cloud cost avoided + human hours saved). [Redaction and impact](docs/studio.md#redaction-and-impact)
- [x] Conduct a comprehensive UI/UX polish pass across the Spotlight HUD, AR Overlay, Approval Pill, Studio, and Judge Sandbox Replay portal.

### Mithun — Systems & Backend Engineer
- [x] Build the Trace Exporter (`taskdive/sandbox/`) bundling scrubbed screenshots, UI graphs, HITL checkpoints, recovery paths, and ROI telemetry into portable replay artifacts.
- [x] Implement FastAPI `/sandbox` endpoints serving standalone replay bundles cleanly in any browser without requiring live Windows UIA hooks.
- [x] Implement end-to-end integration tests, benchmark threshold checks (`execution_time_ms`, Tier-1/Tier-2 ratio, `0 KB Cloud Egress`), and deployment smoke checks.

### Prithiv — UI Designer
- [x] Implement Sandbox Replay playback controls (play/pause, step scrubber, playback speed selector, and grounding layer toggles). [Replay controls](docs/studio.md#judge-replay-controls)
- [x] Finalize demo trace selector cards, empty-state visuals, and responsive layout QA for `/sandbox`. [Trace library](docs/studio.md#judge-replay-controls)

**Phase 5 Exit Gate:** Canonical traces scrub cleanly in `/sandbox`, all 3 PR CI checks and `Merge-to-Main Integration & Build` pass on `main`, and the release build is demo-ready.

---

## Post-Phase 5: Optional Extra Features (Future Enhancements)

> Triggered only after **Phase 5** passes all `main` integration gates. Planned strictly as modular add-ons:

1. **Offline Local Voice Steering (`Ctrl+Shift+Space`)** — Local speech-to-intent pipeline for conversational follow-ups with zero cloud audio egress.
2. **Multi-Monitor & Per-Monitor DPI Calibration** — Dynamic coordinate mapping across heterogeneous multi-display setups.
3. **Custom Policy Rule Editor & Exportable Workflow Templates** — Configurable `EXTERNAL_COMMIT` rule sets and shareable workflow `.json` recipes in `/workflows`.
4. **Guided Judge Tour Mode in `/sandbox`** — Automated callout walkthrough highlighting hybrid grounding, PII tokenization, HITL safety, and episodic recovery.
