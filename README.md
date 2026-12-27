# TaskDive — Zero-Egress Hybrid Desktop Agent

> **TaskDive | AI Agent Hackathon 2026 (Phase-Based Build)**  
> **100% Local · Privacy-First · Hybrid UIA + Vision Grounding · Human-in-the-Loop Safe Execution**

> **Repository status** · See [roadmap.md](roadmap.md) for component status, [SETUP.md](SETUP.md) for local model setup, and run `python scripts/verify_release.py` to validate release invariants.

---

## Set up the TaskDive desktop bar on a Windows laptop

**Use Windows x64 and 64-bit Python 3.12.** Allow internet access for the first setup. Each laptop downloads its own dependencies, CPU build of `llama-server`, Qwen2.5-Instruct 3B, Qwen3-VL 4B and the vision projector (about 5.1–5.4 GB of model files). Command recognition runs on that laptop. You can use the 3B controller without a dedicated GPU or a cloud API key.

### First run

1. In GitHub, select **Code → Download ZIP** and extract the whole folder to a writable location. If you use Git, clone the repository instead.

   ```powershell
   git clone https://github.com/ithyaash3090/TaskDive-AI-Agent-Hackathon-2026.git
   cd TaskDive-AI-Agent-Hackathon-2026
   ```

2. Double-click [**Setup-Spotlight.cmd**](Setup-Spotlight.cmd) in the project folder or run `.\Setup-Spotlight.cmd` in PowerShell. If an older copy is running, first right-click its tray icon and choose **Quit TaskDive**.
3. Leave the console open until you see **four PASS lines** and **TaskDive is ready**. Setup creates `.venv`, checks the model download, trains the small English intent classifier and tests command recognition without touching your apps. It starts **Hybrid AI** in the system tray and adds **Ctrl+Space** at Windows sign-in for this user. Pass `--no-startup` to skip both.
4. Press **Ctrl+Space**, release the keys, type `Could you pull up Notepad for me?` and press **Enter**. Notepad should open or come to the front. Try `Open Calculator and calculate 6 times 7` to check that the controller can click the buttons and verify **42**.

The TaskDive bar follows Windows light or dark app mode. It performs real actions. Leave the target visible while it works. **Esc** interrupts subsequent actions. In tray mode, **×** hides the bar and **Ctrl+Space** brings it back. See [supported requests and limits](docs/native-hud.md#live-desktop-control).

### Run it again

Open PowerShell in the project folder. Choose one launch option.

| Goal | Command |
| --- | --- |
| Start in the tray for this session | `.\.venv\Scripts\pythonw.exe -m taskdive.hud --background` |
| Open the 3B controller in a window on any configured PC | `.\.venv\Scripts\python.exe -m taskdive.hud --desktop` |
| Start now and at Windows sign-in | `.\scripts\spotlight.ps1 -Install` |
| Disable sign-in launch | `.\scripts\spotlight.ps1 -Remove` |

The default tray launcher checks GitHub at launch and every five minutes. After a successful main build, it switches to the new hybrid controller once the bar is hidden and idle. Commands and screen data stay local. See [updates, offline mode and installation on existing laptops](SETUP.md#automatic-updates).

### If commands aren't recognized

Quit the tray app and run the local checks from the project folder.

```powershell
.\.venv\Scripts\python.exe scripts\setup_spotlight.py --check
```

- **Missing files or interrupted download** — Rerun `Setup-Spotlight.cmd`. Git excludes the virtual environment, server binaries and model files.
- **All checks pass but the shortcut fails** — Start the window with `--desktop --no-hotkey` if another app uses Ctrl+Space.
- **The app opens but an action fails** — Try one action at a time. Check that the target is installed, visible and running at the same Windows privilege level as TaskDive. Menu labels currently use English.

For more diagnostics, see the [laptop checklist](SETUP.md#taskdive-on-another-windows-laptop). The launcher updates its own runtime cache and leaves your Git checkout alone.

## Desktop commands

Press **Ctrl+Space**, type a command, then press **Enter**. Live desktop
commands run without a second TaskDive approval. **Esc** interrupts remaining
steps. Windows permissions, account sign-in and app restrictions still apply.

Use **↑** and **↓** to browse the last 50 commands from this session.
Press **↓** past the newest one to restore your unfinished text. Recalling a
command leaves it in the editor until you press **Enter** or click **Run**.

| Command | What to expect |
| --- | --- |
| `Open Paint and draw a circle` | Uses the Oval tool on a blank white part of the canvas and checks the outline. |
| `Open GitHub.com and search for TaskDive` | Opens a search page and checks the site and query. |
| `Open YouTube and search for Yellow by Coldplay and play it` | Opens a matching video and verifies that playback advances after any pre-roll. |
| `Open Calculator and click Open Navigation then click Close Navigation` | Finds the second control after the menu opens. |
| `Open Spotify and play Yellow by Coldplay` | Searches for a song and matches the title and artist. Sign in to the player first. |
| `In Calculator, click Open Navigation` | Invokes a visible control by its accessibility label. |
| `In this app, turn off Shuffle` | Uses the window that had focus before Ctrl+Space. |
| `Open Calculator and switch to Scientific mode` | Reveals navigation and verifies the selection. |
| `Click on Library` | Finds one visible control in the previous window. |
| `Zoom in`, `Page down`, `Next tab` | Runs a fixed shortcut in the focused browser or Notepad. |
| `In the background, select Library in Music` | Uses an accessible selection in one open app without moving the pointer. |
| `In this app, change the theme to dark` | Hybrid mode looks for navigation controls and checks the selected theme. |
| `Check WhatsApp status` | Opens the Status tab. |
| `Open Gmail and send hi to alex@example.com` | Sends the literal message once from the default signed-in Gmail account. Enter authorizes the send. |
| `Archive my chat with Alex M on WhatsApp` | Matches a contact and looks up the chat menu. |

See [desktop control examples and limits](docs/native-hud.md#cross-app-commands).
Named controls depend on what each Windows application exposes.

## WhatsApp messages

In the Windows command bar, `Send hi to Alex M on WhatsApp` sends immediately
when one recipient matches. **Enter authorizes the send**. For a group, use
`Open WhatsApp and send hi to Blue Team Lab` with its full chat title or
`Send hi in the Blue Team Lab group on WhatsApp` to restrict search to groups.
See [WhatsApp setup and matching](docs/native-hud.md#sending-a-whatsapp-message)
for supported interfaces and WhatsApp Web.

## Approval demo

Use `python -m taskdive.hud --demo` for the simulated event sequence and target outline. Try **Send reminder** to open the sample $1,240.00 [Approval Pill](docs/native-hud.md#approval-pill) without sending email. Press **Enter** to approve, **E** to edit or **Esc** to abort. Press **Ctrl+I** to compare fictional invoices with the privacy enclave’s token-masked output.

## Workflows

Choose **Workflows** in TaskDive or **Open Workflows** in its tray menu. To open the same site from the project folder, run `.\.venv\Scripts\python.exe -m web --open`.

The [Workflows page](http://127.0.0.1:8765/workflows) shows your local tasks. Choose **Quick note**, **Calculate**, **Open Apps**, **WhatsApp**, **Send Email**, **Play Media** or **New task**. Select **Open in TaskDive**, review the command on your PC and press **Enter** to run it. Use **Esc** to interrupt. See the [workflow guide](docs/studio.md) for saved tasks and troubleshooting.

Choose **New task → Repeat** to schedule an hourly, daily, weekday, weekly, monthly or custom draft (every 1–365 days). Set the local time, start date and optional inclusive end date. Weekly uses the starting weekday. Monthly uses the starting day or the last day of shorter months. Open **Activity → Scheduled** to see the next draft or stop repeating.

TaskDive stores the full scheduled command in its local SQLite database. Leave out secrets. Keep the desktop app running. The browser can close. When Spotlight is hidden and clear, it presents the draft for review. **Press Enter to run it.** Missed times combine into one draft per schedule when TaskDive becomes available, unless the end date has passed. Stopping a schedule leaves any already presented draft in place.

## The Problem

Millions of critical back-office and cross-application workflows—reconciling invoices, updating legacy ERPs, extracting records from internal dashboards, and transferring structured data across desktop tools—still run inside software that exposes **no APIs**.

| Approach | Why It Breaks in Real Operations |
| :--- | :--- |
| **Traditional RPA** | Relies on brittle pixel coordinates or fragile DOM/UI selectors. A minor app update, DPI scaling change, window resize, or theme shift breaks the automation. |
| **Cloud AI Desktop Agents** | Streams live screenshots, clipboard payloads, or extracted text from banking portals, payroll sheets, and internal ERPs to third-party cloud APIs—violating data-egress and PII compliance boundaries. |
| **Pure-VLM Local Prototypes** | Running full-screen vision inference on every click adds multi-second latency per step, blind pixel blurring strips the context needed to identify fields, and full-frame MSE diffs misfire on blinking cursors, clocks, or loading spinners. |

**The Core Gap:** Teams need an autonomous desktop operator that **sees, reasons, verifies, and recovers across any UI** at near-native speed—while enforcing **0 KB cloud egress**, deterministic safety gates, and remote-inspectable auditability.

---

## What Makes TaskDive Different

Rather than copying prior single-loop VLM wrappers or cloud-assisted planners (such as earlier `Shadow` prototypes), **TaskDive** introduces an original **4-Agent Cooperative Local Architecture** built around **Hybrid Semantic-Visual Graph Grounding**, **Reversible Tokenized Privacy**, **Episodic Visual Recovery**, and a **Hosted Judge Sandbox**.

| Dimension | Prior Prototypes (`Shadow` v1 / v2) | **TaskDive (2026 Architecture)** |
| :--- | :--- | :--- |
| **UI Grounding** | Full-frame local VLM (`v1`) or Cloud CLI + UIA (`v2`) | **Hybrid UIA-First + Cropped Local VLM Graph**: resolves native controls in ~15 ms via accessibility trees; routes only unlabelled/canvas/legacy regions as tight ROI crops to the local VLM (`Qwen3-VL-4B-Instruct` via `llama-server`). |
| **Privacy & PII** | Blind Gaussian blur (`v1`) or sends prompts/excerpts to Cloud (`v2`) | **Reversible Tokenized PII Enclave**: masks sensitive spans visually *and* substitutes typed tokens (`[CARD_1]`, `[EMAIL_1]`) via an ephemeral in-memory vault so reasoning stays intact with **0 KB Cloud Egress**. |
| **Verification** | Full-frame MSE pixel diff (`v1`) or cloud review (`v2`) | **ROI-Scoped SSIM + UIA State Delta**: verifies transitions strictly within the target control's region-of-interest and accessibility property delta—immune to clocks, carets, and background noise. |
| **Self-Healing** | Re-prompt planner on failure | **Episodic Visual Recovery Memory (SQLite)**: classifies blockers (`MODAL_POPUP`, `LOADING_LAG`, `FOCUS_DRIFT`) and caches verified recovery paths locally for instant single-step healing on repeat runs. |
| **Action Safety** | Basic confirmation prompts | Live desktop commands run directly. The vision controller stops on unverified external actions. The offline demo supports approval, editing and cancellation. |
| **Demo & Auditing** | Local loopback dashboard only | **Hosted Interactive Sandbox Replay ("Judge Demo Mode")**: exportable trace viewer with step scrubbing, *Raw → Token-Masked* slider, grounding heatmaps, and ROI telemetry runnable in any browser. |

---

## System Architecture

TaskDive separates perception, privacy enforcement, hybrid grounding, policy safety, and self-healing into four specialized local agents communicating over an in-memory event bus:

```mermaid
flowchart LR
    U["User Input<br/>Ctrl+Space TaskDive / Voice Interrupt"] --> P["1. Privacy Enclave Agent<br/>Offline OCR + NER + Visual Masking<br/>Ephemeral Token Vault (0 KB Egress)"]
    P --> G["2. Hybrid Grounding & Planner Agent<br/>Tier 1: Native UIA Graph (~15ms)<br/>Tier 2: Cropped ROI -> Local llama-server VLM"]
    G --> S["3. Policy Guard & HITL Agent<br/>Risk Classifier (Read / Reversible / Commit)<br/>AR Target Overlay + Approval Pill HUD"]
    S -->|Approved| E["OS Kinematics Executor<br/>Token Re-hydration at Keystroke Time"]
    E --> V["4. State Verifier & Recovery Agent<br/>ROI-Scoped SSIM + UIA Property Delta<br/>Episodic Recovery Graph (SQLite)"]
    V -->|Blocker Classified| G
    V --> L["SQLite Audit & Telemetry Ledger"]
    L --> W["FastAPI Workflow Studio &<br/>Hosted Interactive Judge Sandbox"]
```

---

## Core Innovations

### 1. Hybrid Semantic-Visual Graph (UIA-First, Cropped VLM Fallback)
Instead of paying a 3–5 second VLM inference cost for every routine click or failing when a legacy ERP lacks accessibility metadata, TaskDive fuses both worlds into a **Unified UI Graph**:
- **Tier 1 — Deterministic Accessibility Fast Path (~15 ms):** Queries native Windows UI Automation (`uiautomation`) trees, bounding rectangles, control types, and focus handles. Standard buttons, inputs, tabs, and window layouts execute immediately with zero GPU overhead.
- **Tier 2 — Selective Cropped Vision Path:** When an element lives inside an unlabelled canvas, Electron custom widget, Java Swing table, or legacy ERP frame, TaskDive extracts only the relevant **Region-of-Interest (ROI) tile** overlaid with a lightweight coordinate grid and queries the local quantized VLM (`Qwen3-VL-4B-Instruct` served on `127.0.0.1` via `llama-server`).
- **Cross-Modal Anchor Fusion:** Grounded targets are stored as resilient semantic + relative-offset anchors rather than raw screen coordinates, surviving window moves, resizes, and DPI changes.

### 2. Reversible Tokenized PII Enclave & Zero-Trust Egress Badge
Blindly blurring screenshots destroys the semantic cues a VLM needs to distinguish a *Subtotal* from a *Card Number* or *Vendor Email*.
- **Dual-Pass Offline Sanitizer:** Combines fast local OCR + regex/NER patterns with OpenCV masking *before* any image leaves the capture buffer.
- **Semantic Token Vault:** Replaces redacted spans with deterministic typed placeholders (`[EMAIL_1]`, `[INVOICE_ID_1]`, `[CARD_LAST4]`) inside an encrypted, RAM-only session vault. The local planner reasons over tokens seamlessly; real values are re-hydrated strictly inside the OS keystroke executor.
- **Live Privacy Audit:** Displays a real-time **`0 KB Cloud Egress`** socket telemetry badge alongside a side-by-side **Raw Frame → Token-Masked Frame** diff inspector.

### 3. Policy-Gated Human-in-the-Loop (HITL) Safety Pill
Autonomous agents must never misfire on irreversible operations.
- **Action Risk Classifier:** Every compiled step is tagged `SAFE_READ`, `REVERSIBLE_UI`, or `EXTERNAL_COMMIT` (`Send`, `Pay`, `Delete`, `Submit`, `Approve`, email/message dispatch).
- **AR Approval Pill HUD:** Before any `EXTERNAL_COMMIT`, execution pauses and projects an AR highlight box around the target control alongside a compact top-of-screen Approval Pill showing the exact action and sanitized payload preview—press **`Enter`** to approve, **`Esc`** to abort, or **`E`** to edit inline.

### 4. ROI-Scoped State Verification & Episodic Visual Recovery Memory
Full-frame MSE checks fail constantly due to blinking carets, taskbar clocks, toast notifications, or cursor hover shadows.
- **Targeted Outcome Verification:** Computes **ROI-Scoped SSIM (Structural Similarity)** paired with **UIA Property Deltas** (`Name`, `Value`, `IsEnabled`, active focus) inside the target region to confirm whether an action truly succeeded.
- **Episodic Recovery Graph (SQLite):** When interrupted by unexpected modals, cookie banners, auth prompts, or slow-loading spinners, the Recovery Agent classifies the blocker (`MODAL_POPUP`, `SPINNER_WAIT`, `FOCUS_LOSS`, `LAYOUT_SHIFT`), resolves it, and stores `(app_signature, blocker_class) → recovery_plan` locally so future runs heal deterministically without re-planning.

### 5. Hosted "Interactive Sandbox Replay" (Judge Demo Mode)
The optional inspection tools include a recorded replay viewer. The Workflows website keeps those pages disabled.
- Scrub step-by-step through recorded multi-app desktop traces (e.g., *Invoice PDF → Legacy ERP Entry → Verification Summary*).
- Drag an interactive **Before / After PII Redaction Diff Slider** (*Raw Frame ↔ Token-Masked Frame*).
- Inspect live **Tier-1 UIA vs. Tier-2 VLM Crop** overlays, HITL Approval Pill checkpoints, recovery branches, `execution_time_ms`, and **ROI metrics** (cloud cost avoided + human hours saved) directly in any browser.

### 6. Interruptible TaskDive & Optional Local Voice Steering
- **`Ctrl+Space` TaskDive HUD:** Lightweight top-of-screen command bar with live step breadcrumbs, AR target highlights, and instant **`Esc` interrupt / mid-flight plan steering**.
- **Optional Local Voice Mode (`Ctrl+Shift+Space`):** Extensible hook for offline speech-to-intent and conversational follow-ups without sending audio or screen captures outside localhost.

---

## Example Workflows

| Command in `Ctrl+Space` TaskDive | How TaskDive Executes It |
| :--- | :--- |
| *"Extract invoice totals from `invoice_104.pdf` and enter them into the ERP Billing window."* | PII Enclave tokenizes vendor/bank IDs → UIA reads PDF & locates ERP window → Cropped VLM grounds legacy ERP grid cells → ROI-SSIM verifies entry → HITL Pill pauses before `Submit`. |
| *"Reconcile pending rows in `expenses.xlsx` against the local portal and flag mismatches."* | Hybrid Graph reads spreadsheet cells via Tier-1 UIA/parser → cross-checks portal table via Tier-2 ROI VLM → logs discrepancies + latency/ROI metrics to SQLite. |
| *"Arrange Edge and Notepad side by side and draft the vendor follow-up summary."* | Tier-1 DWM/UIA snaps both windows deterministically in <50 ms → drafts sanitized summary → HITL Approval Pill gates any outbound `Send`. |

---

## Planned Architecture Layout

> Note: This blueprint outlines the target modular structure for the 5-phase hackathon implementation. Source modules will be added cleanly across Phases 1–5 via PRs gated by CI checks.

```text
TaskDive-AI-Agent-Hackathon-2026/
├── README.md
├── roadmap.md
├── .github/
│   ├── scripts/            # CI quality, zero-egress AST guard, and PR/resource budget scripts
│   └── workflows/          # 3 PR checks (Quality, Tests/Zero-Egress, Budget) + 1 Merge-to-Main check
└── (Planned Hackathon Modules)
    ├── taskdive/
    │   ├── enclave/        # Offline OCR/NER PII detector, OpenCV masking & in-memory token vault
    │   ├── graph/          # Tier-1 Windows UIA tree builder + Tier-2 ROI crop VLM grounder
    │   ├── agents/         # Planner, Executor, Verifier & Episodic Recovery orchestration
    │   ├── guard/          # Action risk classifier, 0 KB egress monitor & HITL policy gate
    │   ├── memory/         # SQLite telemetry ledger & episodic blocker recovery store
    │   ├── hud/            # Ctrl+Space TaskDive bar, AR target overlay & Approval Pill
    │   └── sandbox/        # Trace exporter (scrubbed frames + state graph for Judge Mode)
    ├── web/                # FastAPI Studio (/workflows, /audit, /sandbox Judge Replay UI)
    └── tests/              # Deterministic UIA, PII token vault & ROI-SSIM unit tests
```

---

## Tech Stack

| Layer | Planned Technology | Purpose |
| :--- | :--- | :--- |
| **Local VLM Inference** | `Qwen3-VL-4B-Instruct` via `llama-server` | Local vision grounding on cropped ROI tiles (`127.0.0.1`, 0 KB cloud egress) |
| **Native UI Graph** | `uiautomation` + Windows DWM / Win32 APIs | Fast-path ~15 ms semantic control lookup & window layout verification |
| **Capture & Vision** | `mss` + `OpenCV` + `scikit-image` (SSIM) | High-speed DPI-aware capture, ROI cropping, PII masking & state delta verification |
| **Input & AR HUD** | `PyAutoGUI` / `SendInput` + `PyQt5` / `CustomTkinter` | Smooth pointer kinematics, TaskDive bar, AR bounding-box & HITL Approval Pill |
| **Storage & Replay Web** | `SQLite` + `FastAPI` + Jinja2 / Vanilla JS | Execution audit ledger, episodic recovery memory & Hosted Judge Sandbox Replay |

---

## 5-Phase Execution Roadmap

See [roadmap.md](roadmap.md) for detailed team role assignments, per-phase deliverables, and PR/merge CI gate policies.

- [x] **Phase 1 · Core Architecture, Design System & Privacy Enclave:** Repo contracts, local `llama-server` VLM wrapper, `mss` + OpenCV capture, offline PII token vault, and complete UI/UX design system & wireframes.
- [x] **Phase 2 · Hybrid Grounding Graph & Core HUD:** Tier-1 Windows UIA resolver, Tier-2 cropped `Qwen3-VL-4B-Instruct` VLM grounder, Cross-Modal Anchor Fusion, `Ctrl+Space` TaskDive HUD, and AR bounding-box overlay.
- [x] **Phase 3 · Policy Safety Guard, HITL Approval Pill & OS Executor:** `SAFE_READ` / `REVERSIBLE_UI` / `EXTERNAL_COMMIT` risk gating, `0 KB Cloud Egress` monitor, keystroke-time token re-hydration, Approval Pill HUD (`Enter` / `Esc` / `E`), and Workflow Studio (`/workflows`).
- [x] **Phase 4 · ROI-SSIM State Verifier, Episodic Recovery & Audit Studio:** ROI-scoped SSIM + UIA delta verification, SQLite episodic recovery memory, and FastAPI Audit Inspector (`/audit`).
- [x] **Phase 5 · Hosted Judge Sandbox Replay, Benchmarks & Release:** Scrubbed trace exporter, interactive Judge Sandbox Replay (`/sandbox`) with Raw vs. Redacted diff slider, VLM tuning, canonical end-to-end validation, and release on `main`.
- [ ] **Post-Phase 5 · Optional Extra Features:** Offline local voice steering, multi-monitor DPI calibration, custom policy templates, and guided sandbox tour mode.

### CI & Merge Policy

- **Pull Requests to `main` (3 CI Checks):** `CI Quality & Lint`, `Unit Tests & Zero-Egress Guard`, and `PR Size & Latency-Resource Budget`.
- **Merge into `main` (1 CI Check):** `Merge-to-Main Integration & Build` across the full repository.

---

## License

Planned under the **MIT License**. Third-party local models (`Qwen3-VL-4B-Instruct`, etc.) and Python packages retain their respective upstream licenses.
