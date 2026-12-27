"""The public website contains only real tasks and an explicit TaskDive handoff."""

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect

from taskdive.memory.store import AuditRunRecord, AuditStepRecord, TaskDiveMemoryStore
from tests.test_studio import serve_studio
from web import __main__ as launcher
from web.app import app, create_studio_app
from web.preview import app as preview


def test_spotlight_reuses_existing_origin_after_default_port_is_free(monkeypatch):
    opened = []
    monkeypatch.setattr(launcher, "running", lambda port: port == 8769)
    monkeypatch.setattr(launcher.webbrowser, "open", opened.append)
    monkeypatch.setattr(launcher.uvicorn.Server, "run", lambda *a, **kw: pytest.fail())
    assert launcher.main(["--open"]) == 0
    assert opened == ["http://127.0.0.1:8769/workflows"]


def test_one_workflow_site_and_no_showcase_pages():
    assert preview is app
    with TestClient(app) as client:
        page = client.get("/")
        assert page.url.path == "/workflows"
        assert "default-src 'self'" in page.headers["content-security-policy"]
        for path in (
            "/audit",
            "/sandbox",
            "/privacy",
            "/hud",
            "/hud/approval",
            "/design",
        ):
            assert client.get(path).status_code == 404
        assert "Recorded example" not in page.text
        assert "Simulation queue" not in page.text
        assert "TaskDive Studio" not in page.text


@pytest.fixture
def site():
    store = TaskDiveMemoryStore(":memory:")
    drafts = []
    state = {"connected": True, "shortcut": True, "limit": 800}

    def agent(command=None):
        if command is not None:
            drafts.append(command)
        return state.copy()

    try:
        with serve_studio(
            create_studio_app(memory_store=store, spotlight=agent)
        ) as root:
            yield root, store, drafts, state
    finally:
        store.close()


def test_reject_cross_site_or_invalid_drafts(page, site):
    root, _, drafts, _ = site
    url = root + "/api/spotlight"
    headers = {"Origin": root, "X-TaskDive": "workflows"}
    for bad in [{}, {"Origin": root}, {**headers, "Origin": "http://localhost:7000"}]:
        assert (
            page.request.post(url, data={"command": "hello"}, headers=bad).status == 403
        )
    for bad in [
        {"command": "a\nb"},
        {"command": "x" * 801},
        {"command": "a", "start": True},
    ]:
        assert page.request.post(url, data=bad, headers=headers).status == 422
    assert not drafts


def test_theme_follows_system_or_remembers_override(page, site):
    root, _, drafts, _ = site
    page.emulate_media(color_scheme="dark")
    page.goto(root)
    html = page.locator("html")
    system = page.get_by_role("radio", name="System theme")
    dark = page.get_by_role("radio", name="Dark theme")
    expect(system).to_be_checked()
    expect(html).to_have_css("color-scheme", "dark")
    page.emulate_media(color_scheme="light")
    expect(html).to_have_css("color-scheme", "light")

    system.focus()
    page.keyboard.press("ArrowRight")
    expect(dark).to_be_checked()
    expect(html).to_have_css("color-scheme", "dark")
    page.reload()
    expect(dark).to_be_checked()
    expect(html).to_have_css("color-scheme", "dark")
    page.locator(".tile.windows").click()
    expect(page.locator("dialog")).to_have_css("color-scheme", "dark")
    expect(page.locator("#position")).to_have_css("color-scheme", "dark")
    page.keyboard.press("Escape")

    page.get_by_role("radio", name="Light theme").check()
    page.emulate_media(color_scheme="dark")
    page.reload()
    expect(html).to_have_css("color-scheme", "light")
    system.check()
    expect(html).to_have_css("color-scheme", "dark")
    page.reload()
    expect(system).to_be_checked()
    assert drafts == []


def test_command_recall_keeps_typing_and_restores_drafts(page, site):
    root, _, drafts, _ = site
    page.goto(root)
    field = page.locator("#command")
    for command in ("Open Calculator", "Open Notepad", "Open Notepad"):
        page.locator("#new").click()
        field.fill(command)
        field.press("Enter")
        expect(page.locator("dialog")).not_to_be_visible()

    page.locator("#new").click()
    field.press_sequentially("my draft")
    field.press("Shift+ArrowUp")
    expect(field).to_have_value("my draft")
    field.press("End")
    for key, expected in [
        ("ArrowUp", "Open Notepad"),
        ("ArrowUp", "Open Calculator"),
        ("ArrowUp", "Open Calculator"),
        ("ArrowDown", "Open Notepad"),
        ("ArrowDown", "my draft"),
    ]:
        field.press(key)
        expect(field).to_have_value(expected)

    field.press("ArrowUp")
    field.press_sequentially(" again")
    field.press("ArrowUp")
    expect(field).to_have_value("Open Notepad")
    field.press("ArrowDown")
    expect(field).to_have_value("Open Notepad again")
    assert drafts == ["Open Calculator", "Open Notepad", "Open Notepad"]
    field.press("Enter")
    expect(page.locator("dialog")).not_to_be_visible()
    assert drafts[-1] == "Open Notepad again"


def test_theme_sync_keeps_task_and_search_intact(page, site):
    root, _, _, _ = site
    page.emulate_media(color_scheme="light")
    page.goto(root)
    page.locator("#query").fill("example")
    page.locator("#new").click()
    page.locator("#command").fill("Open Calculator")
    other = page.context.new_page()
    other.goto(root)
    other.get_by_role("radio", name="Dark theme").check()
    expect(page.locator("#command")).to_have_css("color-scheme", "dark")
    expect(page.locator("#command")).to_have_value("Open Calculator")
    expect(page.locator("#query")).to_have_value("example")


def test_theme_works_when_storage_is_blocked(page, site):
    root, _, _, _ = site
    page.add_init_script("""Object.defineProperty(window, 'localStorage', {
      get() { throw new DOMException("Blocked", "SecurityError"); }
    })""")
    page.emulate_media(color_scheme="light")
    page.goto(root)
    page.get_by_role("radio", name="Dark theme").check()
    expect(page.locator("html")).to_have_css("color-scheme", "dark")
    expect(page.get_by_text("No tasks yet")).to_be_visible()


@pytest.mark.parametrize("theme", ["light", "dark"])
@pytest.mark.parametrize("width", [320, 390, 768, 1024, 1440])
def test_shortcuts_and_local_assets(page, site, width, theme):
    root, _, drafts, _ = site
    page.emulate_media(color_scheme=theme)
    page.set_viewport_size({"width": width, "height": 800})
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(root)
    expect(page.get_by_text("No tasks yet")).to_be_visible()
    expect(page.locator("#connection")).to_have_text("Open TaskDive")
    expect(page.locator("html")).to_have_css("color-scheme", theme)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.evaluate("[...document.images].every(img => img.naturalWidth)")
    page.locator(".tile.note").click()
    expect(page.locator("#editor .primary")).to_have_text("Open in TaskDive")
    page.get_by_label("Note text").fill("Buy milk")
    page.keyboard.press("Enter")
    expect(page.locator("dialog")).not_to_be_visible()
    page.locator(".tile.calc").click()
    field = page.get_by_label("Expression")
    field.fill("6 / 0")
    page.keyboard.press("Enter")
    expect(page.locator("#error")).to_contain_text("zero")
    field.fill("7 × 6")
    page.keyboard.press("Enter")
    expect(page.locator("dialog")).not_to_be_visible()
    page.locator(".tile.windows").click()
    page.locator("#application").select_option(label="Calculator")
    page.locator("#position").select_option("right")
    page.locator("#editor .primary").click()
    expect(page.locator("dialog")).not_to_be_visible()
    page.locator("#spotlight").click()
    expect(page.locator("#spotlight")).to_be_enabled()
    assert drafts == [
        'Open Notepad and type "Buy milk"',
        "Open Calculator and calculate 7*6",
        "Move Calculator to the right",
        "",
    ]
    assert all(request.startswith(root + "/") for request in requests)


def test_scatter_tracks_the_pointer_and_respects_motion_changes(page, site):
    root, _, drafts, _ = site
    page.emulate_media(reduced_motion="no-preference")
    page.goto(root)
    art = page.locator(".tile.calc .art")
    art.hover(force=True)
    expect(art.locator("canvas")).to_have_count(1)
    expect(art.locator("img")).to_have_css("opacity", "0")
    # The pointer clears the middle of the illustration, preserving the rim.
    page.wait_for_function("""() => {
        const c = document.querySelector('.calc canvas');
        if (!c) return false;
        const ctx = c.getContext('2d');
        const x = c.width / 2, y = c.height / 2;
        const alpha = dx => ctx.getImageData(x + dx, y, 1, 1).data[3];
        return alpha(0) < 12 && alpha(c.height * .24) > 60;
    }""")
    page.mouse.move(0, 0)
    expect(art.locator("canvas")).to_have_count(0)
    expect(art.locator("img")).to_have_css("opacity", "1")
    art.hover(force=True)
    expect(art.locator("canvas")).to_have_count(1)
    page.emulate_media(reduced_motion="reduce")
    expect(art.locator("canvas")).to_have_count(0)
    page.locator(".tile.note").hover()
    expect(page.locator(".art canvas")).to_have_count(0)
    page.locator(".tile.note").click()
    expect(page.get_by_label("Note text")).to_be_visible()
    assert not drafts


def test_saved_work_is_explicit_and_reusable_when_offline(page, site):
    root, _, drafts, state = site
    state["connected"] = False
    page.goto(root)
    expect(page.get_by_role("button", name="TaskDive offline")).to_be_visible()
    page.locator("#new").click()
    page.locator("#command").fill("Launch Paint")
    page.locator("#editor .primary").click()
    expect(page.locator("#error")).to_contain_text("offline")
    expect(page.locator("#command")).to_have_value("Launch Paint")
    assert not page.evaluate("localStorage.length")
    page.locator("summary").click()
    page.locator("#save").click()
    page.reload()
    page.locator("#saved").click()
    page.get_by_text("Launch Paint").click()
    page.locator("#command").fill("Open Paint")
    page.locator("summary").click()
    page.locator("#save").click()
    page.get_by_text("Open Paint").click()
    state.update(connected=True, error="TaskDive is busy.")
    page.locator("#editor .primary").click()
    expect(page.locator("#error")).to_contain_text("busy")
    state.pop("error")
    page.locator("#editor .primary").click()
    expect(page.locator("dialog")).not_to_be_visible()
    assert drafts[-1] == "Open Paint"
    page.locator("#saved").click()
    page.get_by_text("Open Paint").click()
    page.locator("#remove").click()
    expect(page.get_by_text("No saved tasks")).to_be_visible()


def test_live_status_ledger_retry_filter_and_details(page, site):
    root, store, _, state = site
    current = AuditRunRecord(run_id="abc", command="Notepad task")
    state["active"] = current.model_dump()
    page.goto(root)
    expect(page.locator(".badge")).to_have_text("Running")
    store.record_run(
        current.model_copy(
            update={"status": "COMPLETED", "metadata": {"elapsed_ms": 47.5}}
        )
    )
    store.record_step(
        AuditStepRecord(
            run_id="abc",
            step_id="read",
            intent="Read total",
            action_type="read",
            latency_ms=18,
            detail={"payload": "secret"},
        )
    )
    state.pop("active")
    expect(page.locator(".badge")).to_have_text("Completed", timeout=6000)
    page.locator("#status").select_option("failed")
    expect(page.get_by_text("No matching tasks")).to_be_visible()
    page.get_by_text("Clear filters").click()
    page.locator("#query").fill("notepad")
    page.locator(".row").click()
    expect(page.locator("#details")).to_contain_text("Read total")
    expect(page.locator("#details")).to_contain_text("47.5 ms")
    assert "secret" not in page.request.get(root + "/api/workflows/abc").text()
    page.keyboard.press("Escape")
    page.route("**/api/workflows", lambda route: route.abort(), times=1)
    expect(page.locator("#notice")).to_be_visible(timeout=6000)
    expect(page.locator(".row")).to_be_visible()
    expect(page.locator("#notice")).to_be_hidden(timeout=6000)
