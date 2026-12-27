# TaskDive Workflows

## Open Workflows

After [Windows setup](../SETUP.md), click **Workflows** in the Ctrl+Space bar or right-click the tray icon and choose **Open Workflows**. The first click starts the local website. Later clicks open the running site. You can also run `.\.venv\Scripts\python.exe -m web --open` from the project folder.

The main address is [127.0.0.1:8765/workflows](http://127.0.0.1:8765/workflows). If an older server occupies that port, the launcher uses [port 8769](http://127.0.0.1:8769/workflows). Use the same address to access saved tasks. The older `web.app:app` and `web.preview:app` launch commands now serve the same page. Use the project environment and keep the server on loopback.

The **sun**, **monitor** and **moon** buttons in the header select Light, System and Dark. System follows your device and is the default. Workflows remembers your selection in the browser for this address.

## Workflow console

| Choose | Enter |
| --- | --- |
| Quick note | A single line of text for Notepad, up to 512 characters |
| Calculate | A calculation such as `24 × 34` |
| Open Apps | Search for up to eight supported installed apps. Select them in launch order. Expand the shortcut option to name the combination and review it in Spotlight. |
| WhatsApp | Choose Desktop or Web, contact or group, the exact saved name, and a message. |
| Send Email | One Gmail recipient, an optional subject and a message. |
| Play Media | A song or video title to play on YouTube. |
| New task | A [supported command](native-hud.md#live-desktop-control) in your own words |

For window positioning, use **New task** and enter a command such as `Move Calculator to the right`. The app picker orders frequently chosen apps first using local browser counts.

Each widget defaults to **Do Now**. Choose **Schedule for Later** for a one-time draft, or choose **Repeat** to schedule multiple drafts. Keep TaskDive running. Each draft needs review. For WhatsApp and Gmail, sign in first and check the destination carefully. Pressing Enter in Spotlight sends the message.

1. Choose **Open in TaskDive**. The command appears in the desktop bar. Read it and change it if necessary. A busy agent or an existing draft blocks a new draft.
2. Press **Enter** in the bar to start. Keep the target visible. Use **Esc** to interrupt. Completed actions stay in effect. Handle approvals in TaskDive.
3. Return to **Activity → Recent** to see progress and outcomes. The list updates while the page is visible. Select a task to see its recorded steps and timing when available.

In **New task**, press **Up** to recall commands sent to TaskDive from this page. Press **Down** to move forward and restore your draft. You can edit a recalled command before pressing **Enter**. The page keeps up to 50 commands in memory and clears them on reload.

To reuse a command, expand **Save on this device** and choose **Save task**. The browser stores the full command in local storage for that site. Avoid saving sensitive details. Select a saved task to edit, remove or reopen it. Removing a saved task leaves run history intact.

## Find and inspect runs

**Recent** shows activity newest first. **Do Now** lists immediate Spotlight runs. **Scheduled** shows upcoming tasks, reminders and web drafts followed by their past outcomes. **Recurring** narrows that list to repeating items. **Saved** contains reusable commands for this browser. Counts cover the entire tab. Search by description, type or frequency, then filter by status and inclusive local dates. Upcoming items use their due date in Scheduled and Recurring.

Spotlight records short descriptions for immediate commands to keep private input out of the audit ledger. Older tasks may have only a generic title. The schedule journal keeps the task text locally so you can identify occurrences after they leave the queue. Older occurrences that had already left the queue before this update cannot be reconstructed. Desktop tasks run automatically. A web draft marked **Presented** still needs review in Spotlight. **Delivered** means TaskDive displayed a reminder. **Dispatched** means a task was handed off without a recorded outcome yet.

Use **Download** to save a CSV, Excel workbook or JSON file. Choose the whole tab, filtered matches across all pages, or all activity. Export Saved separately. Files include local schedule descriptions and timestamps with time zone offsets. Keep downloads private.

**Clear History** asks for confirmation before removing finished records from Activity and future downloads across tabs. It preserves the audit ledger, saved tasks and active queues. Use **Stop repeating** in a web draft’s details or **Upcoming** in Spotlight to cancel a schedule.

If the header says **TaskDive offline**, start the Windows controller from the same project folder using `.\.venv\Scripts\python.exe -m taskdive.hud --background`. After an update, restart older web servers and let the hidden, idle tray apply the passing build. The tray updater only replaces the desktop runtime. Update the checkout to install website changes. The offline demo does not accept drafts.

## Developer checks

The default site has no sample navigation or demo queue. The optional audit and replay pages require `create_studio_app(inspectors=True)`. Synthetic UI fixtures live in `tests/studio_samples.py`. They have no connection to the desktop.

Install `requirements-dev.txt` and follow the [browser prerequisites](spotlight.md#browser-regression-tests). Run `python -m pytest tests/test_workspace.py tests/native/test_workflows.py` for the site and bridge checks or `python -m pytest tests` for the full suite.
