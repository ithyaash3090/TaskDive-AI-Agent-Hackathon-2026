# TaskDive Studio · Information architecture

Studio combines an interactive workflow queue with recorded examples. Start from the repository
root with Python 3.11+ and the web dependencies. No model files are needed.

```powershell
python -m pip install fastapi uvicorn jinja2 "pillow>=10.4.0" "scikit-image>=0.24.0"
python -m uvicorn web.preview:app --host 127.0.0.1 --port 8765
```

Open [Studio](http://127.0.0.1:8765/workflows). Press Ctrl+C in the terminal to stop it.

## Workflow console

1. Choose **Send reminder**, edit the sample message and keep `[INVOICE_ID_1]` exactly once. The sample recipient is fixed to `[EMAIL_1]`. Use fictional data only. The input checks catch some common mistakes and cannot guarantee removal of personal information.
2. Choose **Add to queue** or press Enter in the message field. Add a **Draft reminder** or **Read invoice total** while the first run is active. The queue accepts eight runs including the active one. **Stop** interrupts the current step and **Cancel** removes a waiting run.
3. At **Approval checkpoint**, verify the run ID, version, Mail target, recipient and message. No timer advances this step. **Edit** opens the inline editor. **Discard** restores the original. **Request review** or Ctrl+Enter creates a new version for explicit approval.
4. Choose **Approve** to finish the simulated send or **Abort** to reject it. Esc inside the checkpoint also aborts. The next run starts automatically. Read and draft stop before an external action.

The queue, pending review and five most recent outcomes live in the page. **Clear history** removes outcomes without affecting pending work. Filtering or selecting a recorded example keeps the queue intact. Reloading the document resets the simulation. The separate Spotlight prototype receives only the selected preset, never the message.

### Find and inspect runs

Search by workflow name, app or run ID and combine the search with the status filter.
Select a row with the mouse or press Enter on its workflow link to focus the detail
panel. Recorded examples show the last step, any approval checkpoint, step timing
from the example, and links to Audit and replay.

For the SQLite-backed view, run `python -m uvicorn web.app:app --host 127.0.0.1 --port 8765`.
Its default store starts empty. Embedded deployments can pass their existing
`TaskDiveMemoryStore` into `create_studio_app`. The **Local ledger** source shows
recent records from that store. Use **Refresh runs** to check for changes or retry
a failed refresh. **Recorded examples** is a separate source. The ledger panel
shows available step counts, grounding, risk and timing. A missing metric or
unconfirmed zero-egress measurement stays unavailable or unmeasured.

## Page hierarchy

| Location | Operator question | Primary region | Supporting region |
| --- | --- | --- | --- |
| [Workflows](http://127.0.0.1:8765/workflows) | What needs attention? | Compose a message, follow active and queued runs, and review external actions. | Filter recorded examples, inspect checkpoints or continue into Audit and replay. |
| [Audit inspector](http://127.0.0.1:8765/audit) | What happened at this step? | Compare total step time, routing counts and egress availability. Select a step in the timeline. | Inspect its risk, target, masked value, timing and any recovery. Open the matching frame. |
| [Judge replay](http://127.0.0.1:8765/sandbox) | What did the agent see? | Play, pause, step or scrub through synthetic frames. Compare example and tokenized text. | Select a step, read the decision and return to the corresponding Audit entry. |
| [Frame comparison](http://127.0.0.1:8765/privacy) | Which fields change after masking? | Play or step through matched sample invoices. Hide the raw side at any time. | Compare the reference and recipient tokens against the unchanged total. |
| [Spotlight](http://127.0.0.1:8765/hud) | What would I approve? | Follow the [HUD walkthrough](spotlight.md) with sample inputs. | Review the actual target outline in the simulated mail window. |
| [Design system](http://127.0.0.1:8765/design) | How are decisions presented? | Review type, color, depth and spacing. | Compare the three risk tiers in the [design guide](design-system.md). |

The left navigation becomes a top bar on tablets. At narrow widths, the selected
detail moves below the list. Row links lead directly to that detail. All actions
are available by keyboard, including arrow keys on the replay slider. Ctrl+Space
in Workflows opens the selected Spotlight example.

## Audit timeline

Open **Audit inspector** and choose a run. Select a timeline step to see its
risk, masked value and target. **Tier 1 · UIA** indicates Windows accessibility
grounding. **Tier 2 · Vision crop** indicates a cropped vision lookup.
The run and step stay in the URL so the same detail opens from a bookmark or replay.

Choose **Expense reconciliation** and open **Recovery branch** to inspect the
cached attempt, the fallback and its verification. Select **Resume at step 3**
to follow the recorded run after focus returns. This example contains fictional
recovery attempts.

### Filter and inspect audit steps

Search the selected run by step or app and combine that search with **Grounding**
and **Risk**. **Reset filters** restores the full timeline. Search stays in the
page and resets when navigating to a different step. Use **Step details** and
**Masked JSON** to inspect the selected row with Enter or Space.

In the SQLite-backed Studio, the run picker labels ledger snapshots and recorded
examples separately. Logged step time uses available step measurements. The
ledger also shows recorded verification, ROI SSIM and recovery information when
present. A default zero is shown as **Unmeasured** when the ledger cannot confirm
that egress was measured. The JSON drawer exposes a fixed set of inspection fields
and omits arbitrary ledger metadata and payloads. The fictional frame comparison
and replay links are available for recorded examples.

## Inspect frames

On **Audit inspector**, select **Prepare reminder** and scroll to **Frame inspection**.
The initial view compares two token-masked frames. **Raw comparison** places the
masked result next to the same frame with fictional values. Press Esc or switch
tabs to restore masking. Raw previews are loaded only when requested.

**ROI delta** compares the masked before and after frames inside the outlined
control. Stronger color indicates greater local structural change. The SSIM
score describes similarity within that crop. A score of 1.000 means identical
structure. For an unchanged comparison, select **Read invoice total**.
These frames are synthetic and the score comes from their pixels.

## Trace navigation

A run key selects a sample and the one-based step selects a moment in it. Audit
defaults to the last step. A new replay defaults to the first. The inspector and
replay links preserve the selected step. Samples include the following paths.

In **Judge replay**, drag the timeline slider, use the arrow keys while it has
focus, or select a step in the list. The green AR outline follows the target
control in the frame. A solid blue boundary identifies the UIA element. A
dashed purple boundary identifies the area sent to the simulated vision path.
The frame, target label, and Audit link update together. The samples are
browser-rendered and run on the Studio server without Windows UIA installed.

- [Invoice reminder](http://127.0.0.1:8765/sandbox?run=invoice&step=4) pauses before sending. Toggle **Mask values** to compare the fictional address with its typed token. Replaying the last step never grants approval.
- [Expense reconciliation](http://127.0.0.1:8765/audit?run=ledger&step=2) shows recovery from focus loss. Follow **View frame** to see the restored ledger window.
- On the [recorded focus-loss step](http://127.0.0.1:8765/sandbox?run=ledger&step=2), choose **Replay recovery** to see the blocker and both attempts in order. Restart the sequence with the same button or move to the next step with the player controls.
- [Arrange workspace](http://127.0.0.1:8765/audit?run=notes) illustrates a completed UIA-only trace with no external commit.

To regenerate and verify portable scrubbed JSON bundles directly from `ClosedLoopRuntime` + SQLite memory (`invoice_pdf_to_erp`, `spreadsheet_reconciliation`, `window_tiling_summary_draft`) into `web/prototypes/traces/`, run:

```powershell
python scripts/record_canonical_traces.py
```

## Judge replay controls

Choose a trace card to open its first step. Use **Play**, **Pause**, the arrow
buttons, or the step slider to navigate. **Speed** adjusts automatic playback
from 0.5× to 2×. Use the **Grounding layers** checkboxes to show or hide the
AR target, UIA element, and VLM layer independently while scrubbing.

On the FastAPI Studio app, the cards come from the packaged scrubbed trace
bundles. The player shows the scrubbed image and applies the recorded target
bounds when they fit the frame. A bundle without steps opens an empty state.
If a step has no image, its details remain available in the timeline. The raw
comparison is available on fictional sample runs.

## Redaction and impact

The **Redaction comparison** slider starts entirely token-masked for the selected
replay step. Move it right to reveal the matching raw sample from the left.
Esc, changing steps, and leaving the tab restore masking. These are fictional
values. Use existing scrubbed artifacts when connecting a hosted bundle.

The **Estimated monthly impact** panel calculates avoided cloud cost as runs
times baseline cloud calls per run times cost per call. Human hours saved are
runs times the difference between manual and operator review minutes, divided
by 60. The defaults are example assumptions. Edit them to model your own
scenario, including cases where review takes longer than manual work.

## Scope and handoff

`web.preview:app` serves GET-only prototypes independently of the future runtime.
The server renders [sample records](../web/prototypes/runs.json) into
[preview templates](../web/templates/preview). Replay and frame comparison include
both forms of synthetic text. Hiding a value with CSS provides no privacy protection. Never put
real traces, raw screenshots or secrets in these fixtures. Audit only renders masked
values. Egress remains unmeasured and all times are illustrative.

The [console partial](../web/templates/preview/workflow_console.html) and
[view](../web/static/workflows.js) consume a [tab-local sample queue](../web/static/workflow-queue.js).
Its timed steps exercise the frontend without an agent connection, OS actions or
server writes. The preview keeps `connect-src 'none'`. For Phase 4, use a runtime
adapter with the authenticated local backend in a separate application. The guard
must bind decisions to the active run, unique request, step, target and masked
payload and revalidate them before dispatch. Never accept simulator decisions in
the executor. Audit and replay continue to show recorded examples only.

For browser tests, install the [browser prerequisites](spotlight.md#browser-regression-tests)
with the web dependencies above and run `python -m pytest tests/test_studio.py`.
For the full suite, install `requirements-dev.txt` and run `python -m pytest tests`.
