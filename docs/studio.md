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
| Arrange windows | An open app and a position, such as Calculator on the right |
| New task | A [supported command](native-hud.md#live-desktop-control) in your own words |

1. Choose **Open in TaskDive**. The command appears in the desktop bar. Read it and change it if necessary. A busy agent or an existing draft blocks a new draft.
2. Press **Enter** in the bar to start. Keep the target visible. Use **Esc** to interrupt. Completed actions stay in effect. Handle approvals in TaskDive.
3. Return to **Recent tasks** to see progress and outcomes. The list updates while the page is visible. Select a task to see its recorded steps and timing when available.

In **New task**, press **Up** to recall commands sent to TaskDive from this page. Press **Down** to move forward and restore your draft. You can edit a recalled command before pressing **Enter**. The page keeps up to 50 commands in memory and clears them on reload.

To reuse a command, expand **Save on this device** and choose **Save task**. The browser stores the full command in local storage for that site. Avoid saving sensitive details. Select a saved task to edit, remove or reopen it. Removing a saved task leaves run history intact.

## Find and inspect runs

Search the current list by task text. Use the filter beside the search field to narrow the 100 most recent runs by status. Recent tasks come from the local SQLite ledger and the running TaskDive session. The desktop controller records fixed task labels. Vision tasks use the existing ledger and its available step details.

If the header says **TaskDive offline**, start the Windows controller from the same project folder using `.\.venv\Scripts\python.exe -m taskdive.hud --background`. After an update, restart older web servers and let the hidden, idle tray apply the passing build. The tray updater only replaces the desktop runtime. Update the checkout to install website changes. The offline demo does not accept drafts.

## Developer checks

The default site has no sample navigation or demo queue. The optional audit and replay pages require `create_studio_app(inspectors=True)`. Synthetic UI fixtures live in `tests/studio_samples.py`. They have no connection to the desktop.

Install `requirements-dev.txt` and follow the [browser prerequisites](spotlight.md#browser-regression-tests). Run `python -m pytest tests/test_workspace.py tests/native/test_workflows.py` for the site and bridge checks or `python -m pytest tests` for the full suite.
