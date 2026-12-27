# TaskDive desktop bar

## Open TaskDive from any app

[Windows setup](../SETUP.md) enables the hybrid tray and Ctrl+Space at sign-in by default. The [updater](../SETUP.md#automatic-updates) checks for passing builds of `main` every five minutes and only switches when the command bar is hidden and idle. Run `.\scripts\spotlight.ps1` to start it again after quitting.

The bar follows the Windows light or dark app mode automatically, including while you type or review a task. The website’s theme switch only affects the website.

Drag the TaskDive name, logo or empty header space to move the bar. When you let go, it stays inside the screen’s work area. **Ctrl+Space** reopens it at the last position you chose on that screen until TaskDive restarts.

Hold **Ctrl** and press **Space** once. Keeping the keys down opens the bar
once. Release them to type, then press **Enter** to run a command. Press
**Ctrl+Space** again to hide the focused bar or interrupt a running action.
In tray mode, **×** or **Alt+F4** interrupts the run, clears the input and
hides the bar. Click the tray icon to reopen it or right-click and choose
**Quit TaskDive** to release the shortcut. If another app owns Ctrl+Space,
TaskDive opens a regular window with a shortcut warning instead.

TaskDive hides after 30 seconds without typing, clicking, moving the pointer
or scrolling inside the bar. Press **Ctrl+Space** to resume an unfinished
command. The timer pauses during runs and approval requests. If neither a
shortcut nor a tray icon is available, the standalone window closes on timeout.

To disable launch at sign-in, run `.\scripts\spotlight.ps1 -Remove`.
Remove the shortcut before moving the checkout, then install it again from
the new location.

## Live desktop control

For a new PC, follow the [Windows setup checklist](../SETUP.md#taskdive-on-another-windows-laptop).
Try `Can you pull up Notepad and jot down "Remember the meeting"?`,
`make this window bigger` or `what's eight plus twelve?`.
If the app asks for clarification, name the application and request one action.

From the repository root on Windows, activate a Python 3.11+ environment. For a new installation, run the following commands. The [full setup](../SETUP.md) includes the vision model and starts the hybrid tray.

```powershell
.\Setup-Spotlight.cmd
```

On Windows, the default launcher selects the local controller when Qwen 3B is
installed. Use `--desktop` to run only that controller. When the 4B vision
agent is also available, the default launcher and tray mode use **Hybrid AI**.
Hybrid mode can pass unsupported requests to the vision agent before desktop
execution starts. Without 3B, the default launcher checks for the vision agent
and falls back to the offline demo. Tray mode requires the 3B setup.

Press **Ctrl+Space** to show the command bar. Type one request and press **Enter**.
TaskDive releases focus before using the mouse or keyboard. Leave the target
visible and let the controller finish. **Esc** or **Ctrl+Space** during a run
stops subsequent actions. Completed actions remain in effect. **Esc** when idle
clears the field, then hides the window. Outside tray mode, **×** or Alt+F4 quits the window.
Use `--no-hotkey` to leave Ctrl+Space free.

| Try typing | Expected behavior |
| --- | --- |
| `Open Notepad` | Brings Notepad to the foreground or launches it. |
| `Open Notepad and type "Hello, TaskDive!"` | Inserts literal text in a blank document. An existing nonempty document stays open. |
| `Switch to Notepad and select all` | Selects text in the current document. You can also request copy, undo or redo. |
| `Open Camera and take photo` | Opens Windows Camera, presses the visible photo shutter once and checks Camera Roll for a new image. Use the same command in Schedule for Later. Allow camera access in Windows first and keep the desktop unlocked. |
| `Open Calculator and calculate 23 + 19` | Clicks the Windows Calculator buttons and checks the displayed answer. |
| `Send hi to Alex M on WhatsApp` | Sends immediately if one saved contact matches and the verified composer is empty. |
| `Restore Calculator` | Returns the window to its normal size. Also supports maximize, minimize and moving a window to the left or right half of the primary work area. |
| `Switch to Notepad and click File` | Opens a supported, visible menu. |
| `Open a new tab` | Uses the active supported browser, Notepad or File Explorer. Next and previous tab also work on versions with tabs. |
| `Scroll down` | Scrolls the center of the foreground window and checks for a visible change. |

The native controller supports Notepad, Calculator, Paint, File Explorer, Edge,
Chrome, Brave, Firefox, Visual Studio Code, Word and Excel, when installed.
You can also request a standalone launch of an app in the
[app catalog](../taskdive/agents/app_catalog.json), such as WhatsApp or Spotify.
Some launches open the web version if the desktop app is unavailable.
Those websites may use the internet. Model inference stays local. Use
English menu labels. Use up to 512 characters for literal Notepad text or a
WhatsApp message. Copy changes the system clipboard. The controller does not
run shell commands, delete files, submit forms or accept arbitrary coordinates.

### Write, save and send a note

Try `Say about Kohli in Notepad, save the file and send that file to Pranav CCE`.
TaskDive writes the note using the local model, saves a new text file in
`Documents/TaskDive`, checks its contents and attaches it to the matching
personal WhatsApp chat. You can add `on WhatsApp Web` to use a browser.
Use the full saved contact name and English Windows and WhatsApp controls.

**Running the complete command authorizes one immediate attachment send.**
To review the generated text first, end the command at `save the file` and
share it yourself after review. For exact wording, try
`Open Notepad and type "Practice starts at five" and save it`.
Only a new file from the same run can be attached. If submission is uncertain,
check WhatsApp before retrying.

For sample writing, try `Open Notepad and type 100 words` or `Write a 50-word intro in a new Notepad`.
TaskDive assembles a fictional introduction locally from complete sentences.
You can request 1 to 200 words. To type the phrase itself, use quotes
as in `Open Notepad and type "100 words"`.

### Scheduled tasks, shortcuts, file search and undo

Open the live desktop bar with **Ctrl + Space**. **Do Now** (**Alt + N**)
keeps the normal command field, history and Run button. Expand **Schedule
for Later** (**Alt + S**) to plan something without leaving the bar.

1. Choose **Task** for a desktop command or saved shortcut, or **Reminder** for a notification.
2. Enter the task or message, then press **Enter** to move to **When**.
   You can also include the time in the task. In that case, choose **Repeat**
   before pressing **Enter**, since Enter saves a complete command.
3. Type a duration like `15 minutes`, a time like `6 PM`, or a date and time
   like `2027-05-21 at 9 AM`.
4. Leave **Repeat** at **Never** for a single occurrence, or choose **Every hour**,
   **Daily**, **Every weekday**, **Weekly**, **Monthly**, or **Custom** (every
   1–365 days). Choose **Schedule** or press **Enter**.

Spotlight runs self-contained commands automatically, including message sends.
For example, enter **Calculate 92 * 7** or **Switch to Notepad and select all**.
Commands that depend on the focused app, such as **Select all**, open in **Do Now**
for review. Undo, deletion and nested schedules also need review.
Choose **Review in Do Now when due** to schedule any Do Now command this way,
including commands that need local vision or an abbreviated message.
Review the target window and command, then press **Enter** to run it.
Repeating drafts require confirmation each time. Editing a draft starts a
separate Do Now task. Use **Reminder** for a notification. Workflows schedules still open
drafts for review. Both follow the PC's local clock. A weekday schedule skips
weekends. A monthly schedule set for the 31st uses the last day of shorter
months and returns to the 31st when available.

**Upcoming** shows the local date and time with a live countdown below it.
Select an item and choose **Edit** or **Cancel**. For repeating items, **Cancel**
stops the whole series. Missed intervals never run in a batch. Pressing **Enter** on a
row opens it for editing. **Esc** discards an edit or collapses the section.
You can also type the full commands in the normal command field.

| Goal | Try this |
| --- | --- |
| Set a one-time reminder | `Remind me to submit my assignment at 6 PM` |
| Schedule an app | `Schedule open Calculator in 10 minutes` |
| Open a chat without sending | `Schedule open WhatsApp and text Pranav CCE in 10 seconds` |
| Send a WhatsApp message | `Schedule open WhatsApp and text Pranav CCE: Hello! in 10 seconds` |
| Send email | `Schedule open Gmail and send "Ready" to alex@example.com at 6 PM` |
| Play music | `Schedule play jazz on YouTube in 15 minutes` |
| Manage upcoming tasks | `List scheduled tasks`, then select a row and choose **Cancel** or type `Cancel task #2` using the displayed number |
| Save a shortcut | `When I say study mode, open Chrome, VS Code, Calculator and Notepad` |
| Use it now or later | `Study mode` or `Schedule study mode tomorrow at 9 AM` |
| Manage shortcuts | `List shortcuts` or `Delete shortcut study mode` |
| Find a file | `Find the presentation I edited yesterday` or `Find physics PDFs in Downloads this week` |
| Reverse the last supported change | `Undo previous task` or `Undo that` |

Keep TaskDive running in the tray for on-time notifications. Times use the
local clock. A time without a date rolls over to tomorrow if it has passed.
An explicit date must be in the future. After a restart, overdue reminders appear
and tasks at least five minutes late become notifications. Tasks
wait during an active task, while you type, or while viewing search or shortcut results.

Shortcuts open up to eight known apps in order. Scheduling a shortcut saves
its current app list, so deleting the shortcut leaves the schedule intact.
For unattended tasks, name the target app. TaskDive checks the command when you
schedule it and plans it again when due. The usual desktop session, sign-in,
and recipient checks still apply. **Scheduling a send authorizes one attempt
at the due time.** For WhatsApp, use `text Full Name: message` or
`send "message" to Full Name`. A name alone opens the chat for you to type.
The local `personal.sqlite3` file stores pending commands, including recipients
and message text, as well as reminders and shortcuts across restarts.

Search uses filenames, file types and last modification times in Documents,
Downloads and Desktop. It reads only metadata and checks up to 50,000 files
through six levels of subfolders. Choose **Show in folder** on one of the
50 newest matches to select it in Explorer.

Undo keeps one change in memory. It can restore a verified Notepad insertion
or clear, restore a window's position or state, or remove a newly created
shortcut or pending task. It stops if the target has changed. Undo cannot
unsend messages, reverse saved files or close apps opened by a shortcut.

### Command history

Press **Up** in the command field to recall the previous command. Press **Up**
again for older entries or **Down** for newer ones. Moving past the newest
entry restores your draft. Editing a recalled command starts a new draft.
Only **Enter** or **Run** submits it, including commands that send messages.
The bar keeps up to 50 commands in memory, including message text. Consecutive
duplicates share an entry. Closing the app or reloading an update clears history.

### Sending a WhatsApp message

Sign in to WhatsApp Desktop on Windows and leave Chats visible. If you use
the browser, say `Send "On my way to campus" to Alex M on WhatsApp Web`.
The desktop controller needs English accessibility labels, including the
chat name in the message box and a Send button.

For an existing group, try `Open WhatsApp and send hi to Blue Team Lab`.
TaskDive searches chat titles first and skips message previews. Use
`Send hi in the Blue Team Lab group on WhatsApp` to search only Groups.
Use the complete group title. TaskDive opens the matching row and checks both
the conversation header and the message box before typing.

For a person, try `Open WhatsApp and send hi to Sam`. A full title wins.
Otherwise, a unique first name can match Sam Taylor even when Samson Jones
also appears. Two people named Sam need a surname or initials. A partial
name cannot authorize sending to a group.

**Pressing Enter on an explicit send command authorizes one real send.**
There is no second approval. Quote messages containing the word “to”.
You can also say `Open WhatsApp and send Hi to Alex Morgan`.
If there is no matching chat and you didn’t specify a group, TaskDive checks
saved contacts by matching the beginnings of name words in order, ignoring case.
If multiple contacts match, repeat the command with a surname or more
initials. It never picks the first result or overwrites an existing draft.
Keep the window in front until the command finishes. If submission is
unconfirmed, check the chat before retrying. A cleared composer confirms
submission in the app and does not guarantee delivery.

### Sending email in Gmail

Sign in to Gmail in the browser TaskDive opens. Use the English Gmail interface
and check which account is the default. Pressing Enter on a send command
authorizes an immediate send from that account.

- `Open Gmail and send hi to alex@example.com`
- `Send "Are you free today?" to alex@example.com with subject "Lunch" via Gmail`
- `In Gmail, send an email to alex@example.com saying Thanks for your help`

TaskDive opens a separate compose tab, fills one literal address and a
single-line message, and leaves the subject blank unless specified. It stops
if the draft already contains text, including automatic signatures, or if
Gmail only shows a contact name and the exact address cannot be verified.
Keep the tab in front. If Gmail closes the tab before TaskDive can confirm
submission, check **Sent** before trying again. TaskDive never retries Send.

### Cross-app commands

Pressing Enter starts supported live commands without another TaskDive
approval. Keep the target visible. A change of focus, a duplicate control or
a missing accessibility label can stop the command. Check the app before
retrying. App and operating system permissions remain in effect.

| Example | Behavior |
| --- | --- |
| `Paint app draw a circle` | Chooses Paint's Oval tool, draws on clear white space and checks the outline. |
| `Open YouTube website and search for jazz piano` | Checks the search URL for the requested site and query. |
| `Open YouTube and search for Yellow by Coldplay and play` | Finds a matching video and checks that its timer advances outside ads. |
| `Open Notes and search for Summer then open it` | Looks for a unique visible result named Summer with an accessible action. |
| `Open Calculator and click Open Navigation then click Close Navigation` | Uses the current state of the same window for both actions. |
| `In this app, click Settings` | Uses the foreground window captured before opening TaskDive. |
| `Click Apply in the Display panel` | Looks only inside the named panel of the previously focused window. |
| `In Notes, select Layout tab then enable Show grid in View panel` | Checks the tab selection, reads the new controls and verifies the switch state. |
| `In the Details panel, fill Title with "Trip notes"` | Targets an empty Title field within the named group. |
| `In Paint, select Brushes` | Looks for a unique, enabled control with that label. |
| `Turn on Shuffle in Music` | Checks the current state before toggling. |
| `In this app, fill Title with "Trip notes"` | Fills an empty non-password field. |
| `Search for summer in Photos` | Uses a dedicated search button or presses Enter in the verified search field. |
| `Open Spotify and play Yellow by Coldplay` | Searches the desktop client or the web player. Specify Spotify Web to force a browser. Quote a title that includes “by”. |
| `Pause on Spotify`, `Next song on Spotify` | Uses the player's visible controls. |

Chain up to eight named controls in one window with “then”. TaskDive looks up
each control again as the interface changes. It checks for a visible change,
selection or setting change after activation. These checks cannot guarantee
that a remote service completed a request.

For a hidden destination, try `Open Calculator and switch to Scientific mode`.
TaskDive can reveal one navigation menu and look again. For a visible control,
`Click on Library` targets the window active before Ctrl+Space. In a browser
or Notepad, `Zoom in`, `Zoom out`, `Reset zoom`, `Page up`, `Page down`,
`Next tab` and `Previous tab` run locally without loading a vision model.

In Hybrid mode, try `In this app, change the theme to dark`. TaskDive reads
accessible controls and uses local Qwen with a masked window or page image
when the next navigation step is unclear. It checks for screen changes while
the model responds, discards stale decisions and verifies each transition.
The same controller handles Do Now, one-time and recurring Spotlight tasks.
For example, try `Open Studio and change layout to Compact then turn off Smart Guides`
in an app with those settings. You can also say `Set brightness to 42% in Studio`
for a labeled slider with a 0–100 range. For an app with a New card button
and an empty Title field, try `Open Studio and create a new card titled "Release notes"`.
TaskDive fills the draft without submitting it.

A request can contain up to eight goals. Adaptive navigation stops after six
actions per goal, sixteen navigation actions overall or three stale decisions
within a goal. It checks selected options, switches, range values, text or
new headings before continuing. Missing controls can trigger another look
inside the same window. TaskDive does not replay completed steps or retry an
unconfirmed click. Local Qwen chooses from visible navigation controls when
the direct match is missing. A model response cannot declare success.
Screen monitoring ends with the task. Apps that draw their own controls
without exposing accessibility information may require manual interaction.

For Office drafts, install the current requirements and have the desktop app
installed. TaskDive creates a new file under `Documents/TaskDive`, reads it
back and checks that the correct application displays its name. It never
edits an existing Office file. Review generated content before relying on it.

| Command | Expected result |
| --- | --- |
| `Open Excel and create a monthly expense tracker with formulas` | Local Qwen proposes headers and a numeric column. TaskDive creates a blank template with a SUM for 100 rows. |
| `Create a spreadsheet with columns Date, Item and Amount and a total in Excel` | Uses the supplied headers and totals the final column without model inference. |
| `Open PowerPoint and create a five-slide presentation about solar energy` | Generates a local text draft with 1–12 slides. The default is five. |
| `Open Clock and set a timer for 10 minutes` | Creates a uniquely named timer in Windows Clock, verifies its duration and checks for the running state. Requires accessible English timer controls. |

Start with `In the background,` for an already open Windows app. For example,
`In the background, select Library in Music` needs a single matching app
window and a control that exposes its selected state. This mode also supports
switches, expanding or collapsing items, and filling empty labeled fields.
It uses direct accessibility actions only. It never launches apps, types
keystrokes, moves the pointer or falls back to vision. Some applications
bring themselves forward when a control changes. After a verified action,
TaskDive tries to restore the original window only if the target took focus
and no keyboard or mouse input occurred. Other focus changes stop the task.

Search alone leaves results open. Add “and play” to start playback in a
supported player. On YouTube, include the artist to distinguish similar
titles. TaskDive ranks visible matches and opens the highest-ranked one.
Keep the tab in front during loading and ads. A login screen, an unavailable
video or a missing timer can prevent confirmation.

TaskDive checks for links nested inside headings. If an accessible control
has no action method, it can click the visible target after checking the
pointer position again. A covered or moved target stops the click.

For Paint, show the Shapes toolbar and leave a blank white area visible.
Supported shapes are circles, ovals, rectangles, squares, triangles and lines.
TaskDive uses the current Paint colors and leaves the result unsaved.
Google, Bing, DuckDuckGo, GitHub and YouTube have direct web search support.
Use the website name, such as “GitHub website”, to prefer a browser.

Focus an app and open TaskDive with **Ctrl+Space**. Use the visible names of
controls and their containing panels, groups, toolbars, sidebars or dialogs.
The direct controller reads Windows UI Automation on demand. A named panel
must be visible or exposed after selecting the requested tab. The local planner
also receives panel context for relevant controls. If the panel changes, check
the new view before retrying. Apps with custom graphics, inaccessible
controls, or different language settings may expose no matching control. If an
installed app's process has a different name, focus it and say “in this app”.
TaskDive stores its preferred control methods and standard playback button
labels in the local state directory under `control-patterns.json`. Removing
that file resets these preferences. It contains no typed content, song names
or contact names. Requests to web apps use the network and may appear in the
browser or account history.

### More WhatsApp commands

Use a signed-in English interface. Commands act on one contact at a time.

* `Voice call Alex M on WhatsApp` and `Video call Alex M on WhatsApp` request a
  real call. The app may need microphone and camera access.
* `Check WhatsApp status` opens the list. `Check Alex M's WhatsApp status`
  requests a matching visible update. Viewing it may be visible to the contact.
* `Archive my chat with Alex M on WhatsApp` also accepts unarchive, pin and
  unpin. Try `Mark Alex M as unread on WhatsApp` or `Open WhatsApp call history`.
* `Delete my last text to Alex M on WhatsApp` requests **Delete for everyone**.
  TaskDive checks the most recent visible outgoing plain text at the bottom of
  the chat. If it cannot verify the message, the single-message dialog or the
  requested option, it stops. Only an explicit `for me` selects local deletion.

### Other desktop commands

The local planner uses Qwen2.5-Instruct 3B on `127.0.0.1:8081`. A separate
classifier trained on [English templates](../taskdive/agents/desktop_intents.json)
recognizes common paraphrases and typos. It uses word and character features
and ridge regression. Literal text stays in the vault. The classifier is
trained from the bundled examples only. Qwen's GGUF weights stay unchanged.
Run `python scripts/train_spotlight.py` to rebuild the classifier or append
`--evaluate tests/fixtures/spotlight_commands.json` to check plans without
executing them. The fixtures are regression examples for supported commands.

Qwen converts the command into at most eight validated actions. Literal text is held in a
temporary vault until insertion. Screenshots are processed in memory.
Windows UI Automation provides control identities and bounds. OpenCV checks
edges and matches each target against a fresh, wider crop. The controller
checks the control under the pointer again before clicking. When an app has
no visible taskbar button it can launch from its installed path. The controller
checks the foreground process and visible window before continuing. Some
actions, including scrolling, can only be verified by a visible change.
If verification fails, check the affected window before retrying.

## Vision agent

Run `python -m taskdive.hud --live` to use Qwen3-VL-4B-Instruct even when the
3B model is installed. TaskDive uses the local server on `127.0.0.1:8080`
or starts it if the binary and weights are available. The live desktop runner
does not show an approval prompt. An external action proposed by vision must
match the operator's command or execution stops. **Esc** interrupts a run.

## Simulation

Run `python -m taskdive.hud --demo` to use the original preview without
capturing the desktop or taking OS actions. **Send reminder** starts the approval
example. Other nonblank inputs start an inspection.

- On Windows, **Ctrl+Space** brings TaskDive to the active screen or hides it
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
off the UI thread. The standalone launcher uses `DesktopRunner` for `--desktop`,
`LiveHudRunner` for `--live` and `DemoRun` for `--demo`.

Only the local signal carries the run ID and typed command. The corresponding
`COMMAND_SUBMITTED` event carries the run ID without the input text because the
bus retains history. Send progress as `ExecutionEvent` objects with that run ID.

| Topic | Payload | Effect |
| --- | --- | --- |
| `PLAN_COMPILED` | `steps` list of PlannedStep objects, dictionaries with step_id, or IDs | Builds a numbered trail without revealing plan text. |
| `AGENT_STATE_CHANGED` | `state` matching AgentState and optional `step_id` | Updates the status and highlights the active step. |
| `APPROVAL_REQUESTED` | `step` and optional unique `request_id` | Pauses for a decision on one external action. |
| `APPROVAL_DECIDED` | ApprovalDecision fields, `request_id`, `target_id` | Returns the operator's decision to the local guard. |
| `BLOCKER_DETECTED` | `blocker`, optional `step_id`, `attempt`, `max_attempts`, `cached` | Identifies the blocker and retry progress. |
| `RECOVERY_APPLIED` | Matching step and attempt | Shows verification in progress. |
| `STATE_VERIFIED` | Matching step and attempt, boolean `passed` | Shows recovery confirmed or the need for another attempt. |
| `EGRESS_ALERT` | No text required | Shows failure and stops accepting updates for that run. |

Terminal states ignore late updates. Qt queues events from worker threads.
Close the window when done to remove the subscription. Test with
`python -m pytest tests/native`. The default headless tests do not reserve a real shortcut.

## Recovery feedback

Enter **Recover ledger** in the simulation to replay focus loss, a failed
cached attempt and a verified fallback. Repeat the command to see the same
sequence. **Stop** or Esc interrupts the replay.

The HUD shows a distinct verification state after a recovery action. It marks
the step recovered after receiving a passing result for that attempt. Workers
should publish the same run ID, step ID and attempt number across the three
events. Attempts increase within a recovery sequence. The runtime owns blocker
classification, retry limits and dispatch. The HUD displays the worker's state
and keeps pending approvals separate from recovery feedback.

## Approval Pill

Enter **Send reminder** and wait for the review. Check the target, recipient
and message. **Enter** approves the displayed action once. **Esc**, **Abort**
or closing TaskDive rejects it. **E** edits the masked text. Enter inside the
editor adds a line break. **Request review** submits an edit for another review.
No timer can approve a request. The demo continues only after approval.

The local guard should pause execution before publishing `APPROVAL_REQUESTED`.
Send a `PlannedStep` or its serialized form under `payload["step"]`. Include a
stable step ID, action type, named target with geometry, `EXTERNAL_COMMIT` risk
and the sanitized payload. The action label and control name must also be safe
to display. The HUD checks known PII patterns. The producer must sanitize before
publishing since the bus retains events. Use a new request ID for each revision.
The event ID is the default request ID.

Consume `APPROVAL_DECIDED` only for the exact active run, request, step and
target. Revalidate the unchanged target, risk and payload before execution.
An edit has `approved=False`, `requires_reapproval=True` and masked text in
`edited_payload`. Submit a new request after checking that revision. Missing,
stale and invalid decisions never grant permission. The standalone demo handles
these responses locally. The production guard and executor must enforce the pause.

## Editing and target focus

Press **E** to open the drawer. Keep the bracketed tokens in their original
order. The counter and inline warning update as you type. **Discard edits**
restores the request. **Ctrl+Enter** requests review only after a valid change
of up to 500 characters. It cannot approve the returned revision. **Esc** still
aborts the whole action. Pattern checks cannot identify all personal data.

During review, the amber outline uses the queued step's own target, including
while the drawer is open. In the simulation this is the Send control in a sample
draft. The outline stays until a decision, invalidation or replacement request.
Hiding TaskDive hides the outline. Reopening restores the current review.
Off-screen targets have no outline. If the target moves, invalidate the old
request and supply a fresh one. A new grounding event during review stops the run.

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

The window ignores pointer input and does not take focus. TaskDive moves out of
the way when the opposite edge is clear. Outside review the outline expires after five seconds
without a fresh target and clears on invalid data, step changes, verification,
recovery, interruption or hiding TaskDive. Re-publish updated geometry after
moving a target. This view never clicks the control or grants approval.

## Frame comparison

In simulation, press **Ctrl+I** or choose **Compare frames**. The HUD renders three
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
