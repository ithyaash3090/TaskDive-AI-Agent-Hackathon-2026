# Spotlight and approval walkthrough

Open [hud.html](../web/prototypes/hud.html) locally. Select a command and press **Start**.
The page simulates one mail window and three paths. No global shortcut, desktop access,
model inference, network request or real send is required. Use sample text only.
Commands are limited to the three examples. The editor checks for the invoice token
but does not detect personal information.

## Operator flow

| State | Highlight and evidence | Decision |
| --- | --- | --- |
| Spotlight | Select the read, draft or send example. | Ctrl+Space focuses the command. Enter starts. Unknown commands stay here. |
| Read | The attachment has a vision outline and sample confidence. | Read amount ends a read-only run or moves to draft. |
| Draft | The outline follows the message body. | Fill draft ends a draft-only run or pauses at review. |
| Review | The approval pill shows recipient, text, risk and Send target. | Enter on Approve completes the simulation. E opens the editor. Esc aborts. |
| Edit | The outline returns to the body. | Enter inserts a line break. Save validates and returns to review. Discard restores the previous text. |
| Interrupted or complete | The target outline and draft clear. | New run or Ctrl+Space returns to Spotlight. |

Use **Esc** to interrupt any active step, including editing. **Reset demo** starts over.
Ctrl+Space refocuses the current decision during a run. Buttons offer the same flow when
the OS or an input method reserves a shortcut. Tab and Enter retain normal button behavior.
The prototype advances manually so reviewers can inspect each transition. Confidence
values are examples. CSS binds the outline to its target during resizing.

## Approval Pill preview

Start the [Studio preview](studio.md) and open [Approval Pill](http://127.0.0.1:8765/hud/approval)
under Prototypes. Select a sample to inspect the shared risk badge, keycaps or edit
validation. Use the Spotlight simulation to exercise the shortcuts and approval flow.

## Implementation handoff

Phase 2 replaces the sample targets with UI Automation or cropped vision bounds and
moves the page-local shortcut to the desktop. Phase 3 supplies the policy decision,
a sanitized payload and an executor. A changed target or payload requires another
review. The simulation must remain separate from the execution path.

## Browser regression tests

Install `python -m pip install -r requirements-ui-tests.txt` and run `python -m pytest tests/test_design.py tests/test_hud.py`.
Tests use installed Edge on Windows, Google Chrome on Ubuntu runners or a Playwright
Chromium installation (`python -m playwright install chromium` on Linux and macOS).
Set `TASKDIVE_CHROMIUM` to a Chromium executable path to override discovery.
