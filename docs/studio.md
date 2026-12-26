# TaskDive Studio · Information architecture

Studio gives an operator three views of the same sample run. Start from the repository
root with Python 3.11+ and the web dependencies. No model files are needed.

```powershell
python -m pip install fastapi uvicorn jinja2
python -m uvicorn web.preview:app --host 127.0.0.1 --port 8765
```

Open [Studio](http://127.0.0.1:8765/workflows). Press Ctrl+C in the terminal to stop it.

## Page hierarchy

| Location | Operator question | Primary region | Supporting region |
| --- | --- | --- | --- |
| [Workflows](http://127.0.0.1:8765/workflows) | What needs attention? | Choose a sample command, open Spotlight or filter the run queue by status. | Inspect the selected run's steps and latest checkpoint. Continue into Audit or replay from the start. |
| [Audit inspector](http://127.0.0.1:8765/audit) | What happened at this step? | Compare total step time, routing counts and egress availability. Select a step in the timeline. | Inspect its risk, target, masked value, timing and any recovery. Open the matching frame. |
| [Judge replay](http://127.0.0.1:8765/sandbox) | What did the agent see? | Play, pause, step or scrub through synthetic frames. Compare example and tokenized text. | Select a step, read the decision and return to the corresponding Audit entry. |
| [Frame comparison](http://127.0.0.1:8765/privacy) | Which fields change after masking? | Play or step through matched sample invoices. Hide the raw side at any time. | Compare the reference and recipient tokens against the unchanged total. |
| [Spotlight](http://127.0.0.1:8765/hud) | What would I approve? | Follow the [HUD walkthrough](spotlight.md) with sample inputs. | Review the actual target outline in the simulated mail window. |
| [Design system](http://127.0.0.1:8765/design) | How are decisions presented? | Review type, color, depth and spacing. | Compare the three risk tiers in the [design guide](design-system.md). |

The left navigation becomes a top bar on tablets. At narrow widths, the selected
detail moves below the list. Row links lead directly to that detail. All actions
are available by keyboard, including arrow keys on the replay slider. Ctrl+Space
in Workflows opens the selected Spotlight example.

## Trace navigation

A run key selects a sample and the one-based step selects a moment in it. Audit
defaults to the last step. A new replay defaults to the first. The inspector and
replay links preserve the selected step. Samples include the following paths.

- [Invoice reminder](http://127.0.0.1:8765/sandbox?run=invoice&step=4) pauses before sending. Toggle **Mask values** to compare the fictional address with its typed token. Replaying the last step never grants approval.
- [Expense reconciliation](http://127.0.0.1:8765/audit?run=ledger&step=2) shows recovery from focus loss. Follow **View frame** to see the restored ledger window.
- [Arrange workspace](http://127.0.0.1:8765/audit?run=notes) illustrates a completed UIA-only trace with no external commit.

## Scope and handoff

`web.preview:app` serves GET-only prototypes independently of the future runtime.
The server renders [sample records](../web/prototypes/runs.json) into
[preview templates](../web/templates/preview). Replay and frame comparison include
both forms of synthetic text. Hiding a value with CSS provides no privacy protection. Never put
real traces, raw screenshots or secrets in these fixtures. Audit only renders masked
values. Egress remains unmeasured and all times are illustrative.

Phase 3 supplies live queue and approval state. Phase 4 connects the audit ledger
and verifier. Phase 5 needs scrubbed replay bundles and a separate release surface.
Keep the preview isolated when connecting those features.

For browser tests, install the [browser prerequisites](spotlight.md#browser-regression-tests)
with the web dependencies above and run `python -m pytest tests/test_studio.py`.
For the full suite, install `requirements-dev.txt` and run `python -m pytest tests`.
