# Native Spotlight

From the repository root, run the following with Python 3.11 or newer.

```powershell
python -m pip install "PyQt5>=5.15.10" "pydantic>=2.8" numpy mss opencv-python
python -m taskdive.hud
```

The standalone window is a simulation. It does not capture the desktop, interpret
commands or execute actions. Any nonblank sample input starts the same short run.

- On Windows, **Ctrl+Space** brings Spotlight to the active screen or hides it
  if focused. Hiding preserves the current run. Use `--no-hotkey` to leave the
  shortcut free. If registration fails, the window stays available.
- **Enter** starts one run. Follow the status and numbered steps. **Esc** or
  **Stop** interrupts the HUD run and publishes an interrupt request. An executor
  must handle that request before it can guarantee a stop outside the HUD.
- **Esc** when idle clears the field, then hides the window if the global
  shortcut is available. Use **×** or Alt+F4 to quit and release the shortcut.

## Embedding

After creating a QApplication on the GUI thread, construct a `HudSession(bus)`
from `taskdive.hud.session` and a `Spotlight(session)` from `taskdive.hud.spotlight`.
Keep both alive. Connect `session.commandRequested` to the local intake handler
before calling `window.present()` and `window.enable_hotkey()`. Queue expensive work
off the UI thread. The standalone launcher adds a separate `DemoRun` for testing.

Only the local signal carries the run ID and typed command. The corresponding
`COMMAND_SUBMITTED` event carries the run ID without the input text because the
bus retains history. Send progress as `ExecutionEvent` objects with that run ID.

| Topic | Payload | Effect |
| --- | --- | --- |
| `PLAN_COMPILED` | `steps` list of PlannedStep objects, dictionaries with step_id, or IDs | Builds a numbered trail without revealing plan text. |
| `AGENT_STATE_CHANGED` | `state` matching AgentState and optional `step_id` | Updates the status and highlights the active step. |
| `APPROVAL_REQUESTED` | Optional `step_id` | Displays a pending decision. No approval is issued. |
| `BLOCKER_DETECTED`, `RECOVERY_APPLIED` | Optional `step_id` | Shows recovery and return to grounding. |
| `EGRESS_ALERT` | No text required | Shows failure and stops accepting updates for that run. |

Terminal states ignore late updates. Qt queues events from worker threads.
Close the window when done to remove the subscription. Test with
`python -m pytest tests/native`. The default headless tests do not reserve a real shortcut.

## Target overlay

Start a simulated run to see the outline follow the amount on a synthetic invoice.
The sample window supplies its own control geometry. Production callers should
publish a `TARGET_GROUNDED` event with the active run ID and the resolved control.

```python
bus.publish(ExecutionEvent(
    topic=EventTopic.TARGET_GROUNDED,
    run_id=run_id,
    source_agent="graph",
    payload={"target": node, "step_id": step_id},
))
```

Use a `UIElementNode` or its serialized dictionary. Supply physical desktop pixels
in `bounds`. Convert crop-relative coordinates first using the grounding module.
The shared BoundingBox contract currently requires nonnegative coordinates.
The overlay maps the visible portion to the screen with the largest intersection.
It displays the source (UIA, Vision or Recovery) and confidence, never the control text.

The window ignores pointer input and does not take focus. Spotlight moves out of
the way when the opposite edge is clear. The outline expires after five seconds
without a fresh target and clears on invalid data, step changes, verification,
recovery, interruption or hiding Spotlight. Re-publish updated geometry after
moving a target. This view never clicks the control or grants approval.

## Frame comparison

Press **Ctrl+I** or choose **Compare frames**. The standalone HUD renders three
fictional invoices and passes each through `PIIEnclave.process_frame` with known
word boxes. This exercises detection, tokenization and OpenCV masking without
starting OCR or taking screenshots. Each example has its own temporary vault.
Use **Pause** to inspect the reference, recipient and unchanged amount.

The embedded HUD (`demo=False`) accepts the enclave’s synchronized frame output.
Run capture and OCR outside the GUI thread. Deliver the masked result to the
widget on the GUI thread, for example with a queued Qt signal.

```python
# Connect once during setup, before starting the worker
# frame_ready = pyqtSignal(str, object, object, object) on the worker class
worker.frame_ready.connect(window.preview.display_enclave_frame, Qt.QueuedConnection)

# In the worker, with an existing CapturedFrame and PIIEnclave instance
masked_bgr, metadata = enclave.process_frame(captured, run_id=run_id)
self.frame_ready.emit(run_id, masked_bgr, metadata, enclave.vault)
```

The widget accepts only the active run while open. Raw pixels stay in the vault
until **Hold to reveal** is pressed and a new frame arrives. The lookup uses that
frame’s ID. Releasing, losing focus or reaching six seconds hides the raw view.
Closing the panel, ending the run or four seconds without an update clears both
thumbnails. The session owner remains responsible for clearing the vault.
Keep image buffers off the event bus. The preview relies on the enclave’s output
and cannot guarantee every sensitive field was detected.

Studio’s [frame comparison](http://127.0.0.1:8765/privacy) uses fictional records
only. Both example values and tokens are in the page. The visibility control is
for reviewing the layout and must never be used to protect real data.
