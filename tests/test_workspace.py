"""The public website contains only real tasks and an explicit Spotlight handoff."""

import pytest
from fastapi.testclient import TestClient
from playwright.sync_api import expect

from taskdive.memory.store import AuditRunRecord, AuditStepRecord, TaskDiveMemoryStore
from tests.test_studio import serve_studio
from web.app import app, create_studio_app
from web.preview import app as preview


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


@pytest.mark.parametrize("width", [320, 390, 768, 1024, 1440])
def test_shortcuts_and_local_assets(page, site, width):
    root, _, drafts, _ = site
    page.set_viewport_size({"width": width, "height": 800})
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(root)
    expect(page.get_by_text("No tasks yet")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.evaluate("[...document.images].every(img => img.naturalWidth)")
    page.locator(".tile.note").click()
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


def test_saved_work_is_explicit_and_reusable_when_offline(page, site):
    root, _, drafts, state = site
    state["connected"] = False
    page.goto(root)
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
    state.update(connected=True, error="Spotlight is busy.")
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
