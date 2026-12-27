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
def site(monkeypatch):
    monkeypatch.setattr("web.workspace.installed_apps", lambda: ["Calculator", "Notepad", "Paint", "WhatsApp"])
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
    page.locator(".tile.apps").click()
    expect(page.locator("dialog")).to_have_css("color-scheme", "dark")
    expect(page.locator("#when")).to_have_css("color-scheme", "dark")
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
    field.fill("1 / (5 - 5)")
    page.keyboard.press("Enter")
    expect(page.locator("#error")).to_contain_text("zero")
    field.fill("24x34x(65-55)+43")
    page.keyboard.press("Enter")
    expect(page.locator("dialog")).not_to_be_visible()
    page.locator(".tile.calc").click()
    field.fill("7 × 6")
    page.keyboard.press("Enter")
    expect(page.locator("dialog")).not_to_be_visible()
    page.locator(".tile.apps").click()
    page.locator("#app-search").fill("calc")
    page.locator(".app-choice").click()
    page.locator("#editor .primary").click()
    expect(page.locator("dialog")).not_to_be_visible()
    page.locator("#spotlight").click()
    expect(page.locator("#spotlight")).to_be_enabled()
    assert drafts == [
        'Open Notepad and type "Buy milk"',
        "Open Calculator and calculate 24*34*(65-55)+43",
        "Open Calculator and calculate 7*6",
        "Open Calculator",
        "",
    ]
    assert all(request.startswith(root + "/") for request in requests)


def test_scatter_tracks_the_pointer_and_respects_motion_changes(page, site):
    root, _, drafts, _ = site
    page.emulate_media(reduced_motion="no-preference")
    page.goto(root)
    art = page.locator("#particles")
    expect(art).to_be_visible()
    expect(page.locator(".sculpture img")).to_be_hidden()
    expect(page.locator(".shortcuts img")).to_have_count(0)

    # Measure patches of the top face, independent of the exact dot pattern.
    page.evaluate("""() => {
        const canvas = document.querySelector('#particles');
        const ctx = canvas.getContext('2d');
        window.density = fraction => {
            const x = canvas.width * fraction, y = canvas.height * .28;
            const pixels = ctx.getImageData(x - 8, y - 8, 16, 16).data;
            let alpha = 0;
            for (let i = 3; i < pixels.length; i += 4) alpha += pixels[i];
            return alpha / 256;
        };
    }""")
    box = art.bounding_box()

    def hover_at(fraction):
        page.mouse.move(
            box["x"] + box["width"] * fraction, box["y"] + box["height"] * 0.28
        )

    initial = page.evaluate("[density(.45), density(.65)]")
    assert min(initial) > 40
    hover_at(0.45)
    page.wait_for_function("() => density(.45) < 12 && density(.65) > 40")
    hover_at(0.65)
    page.wait_for_function("() => density(.65) < 12 && density(.45) > 40")
    page.mouse.move(0, 0)
    page.wait_for_function(
        "expected => density(.45) === expected[0] && density(.65) === expected[1]",
        arg=initial,
    )
    hover_at(0.45)
    page.wait_for_function("() => density(.45) < 12")
    page.emulate_media(reduced_motion="reduce")
    expect(art).to_be_hidden()
    expect(page.locator(".sculpture img")).to_be_visible()
    page.locator(".sculpture").hover()
    expect(art).to_be_hidden()
    page.locator(".tile.note").click()
    expect(page.get_by_label("Note text")).to_be_visible()
    assert not drafts


def test_workflow_navigation_and_cursor_scroll(page, site):
    root, _, drafts, _ = site
    page.set_viewport_size({"width": 1280, "height": 720})
    page.goto(root)
    page.get_by_role("link", name="Show workflows").click()
    expect(page.locator("#workflows")).to_be_focused()
    expect(page.locator(".tile.note")).to_be_in_viewport()
    page.get_by_role("button", name="How it works").click()
    expect(page.get_by_role("dialog")).to_contain_text("press Enter")
    page.keyboard.press("Escape")
    rail = page.locator(".rail").bounding_box()
    x, y = rail["x"] + rail["width"] / 2, rail["y"]
    page.mouse.move(x, y + 5)
    page.mouse.down()
    page.mouse.move(x - 45, y + rail["height"] + 5)
    page.mouse.up()
    back = page.get_by_role("link", name="Back to top")
    expect(back).to_be_in_viewport()
    back.click()
    page.wait_for_function("() => window.scrollY === 0")
    expect(page.locator("#new")).to_be_in_viewport()
    assert not drafts


def test_mobile_navigation_preserves_focus_until_activation(page, site):
    root, _, drafts, _ = site
    page.set_viewport_size({"width": 320, "height": 740})
    page.goto(root)
    toggle = page.get_by_role("button", name="Navigation")
    menu = page.get_by_role("navigation", name="Main")
    toggle.click()
    page.keyboard.press("Tab")
    expect(menu.get_by_role("link", name="Overview")).to_be_focused()
    page.keyboard.press("Escape")
    expect(toggle).to_be_focused()
    expect(menu).to_be_hidden()
    toggle.click()
    menu.get_by_role("link", name="Activity").click()
    expect(menu).to_be_hidden()
    expect(page.locator("#activity")).to_be_focused()
    expect(page.locator("#query")).to_be_in_viewport()
    toggle.click()
    page.keyboard.press("Tab")
    page.keyboard.press("Tab")
    page.keyboard.press("Enter")
    expect(menu).to_be_hidden()
    expect(page.locator("#workflows")).to_be_focused()
    expect(page.locator(".tile.note")).to_be_in_viewport()
    assert not drafts


def test_hero_follows_system_preference_without_controls(page, site):
    root, _, drafts, _ = site
    page.emulate_media(reduced_motion="no-preference")
    page.add_init_script("localStorage.setItem('taskdive.motion', 'off')")
    page.goto(root)
    expect(page.locator(".art-tools, #effects")).to_have_count(0)
    expect(page.locator(".tile .lines")).to_have_count(6)
    expect(page.locator("#particles")).to_be_visible()
    page.emulate_media(reduced_motion="reduce")
    expect(page.locator("#particles")).to_be_hidden()
    expect(page.locator("html")).to_have_css("scroll-behavior", "auto")
    page.emulate_media(reduced_motion="no-preference")
    expect(page.locator("#particles")).to_be_visible()
    assert not drafts


def test_workflow_previews_match_only_valid_drafts(page, site):
    root, _, drafts, _ = site
    page.goto(root)
    preview = page.locator("#preview")
    page.locator(".tile.apps").click()
    page.locator(".app-choice", has_text="Paint").click()
    page.locator(".app-choice", has_text="Notepad").click()
    expect(preview).to_have_text("Open Paint and Notepad")
    page.keyboard.press("Escape")
    page.locator(".tile.note").click()
    expect(preview).to_be_hidden()
    page.locator("#command").fill("Buy milk")
    expect(preview).to_have_text('Open Notepad and type "Buy milk"')
    page.keyboard.press("Escape")
    page.locator(".tile.calc").click()
    page.locator("#command").fill("7 × 6")
    expect(preview).to_have_text("Open Calculator and calculate 7*6")
    page.locator("#command").fill("7 / 0")
    expect(preview).to_be_hidden()
    assert not drafts
    page.locator("#command").fill("7 ÷ 2")
    expected = preview.inner_text()
    page.keyboard.press("Enter")
    expect(page.locator("dialog")).to_be_hidden()
    assert drafts == [expected] == ["Open Calculator and calculate 7/2"]


def test_keyboard_shortcuts_examples_and_filter_reset(page, site):
    root, store, drafts, _ = site
    for index, name in enumerate(["Notepad", "Calculator"]):
        store.record_run(
            AuditRunRecord(run_id=str(index), command=name, status="COMPLETED")
        )
    page.goto(root)
    page.keyboard.press("Control+k")
    page.get_by_role("button", name="Open File Explorer").click()
    expect(page.locator("#command")).to_have_value("Open File Explorer")
    expect(page.locator("#command")).to_be_focused()
    expect(page.locator("#length")).to_have_text("18 / 800")
    page.keyboard.press("Escape")
    page.keyboard.press("Control+/")
    expect(page.locator("#query")).to_be_focused()
    page.locator("#query").fill("note")
    page.locator("#status").select_option("completed")
    expect(page.locator("#filter-name")).to_have_text("Completed")
    expect(page.locator("#result-count")).to_have_text("1 match")
    page.get_by_role("button", name="Reset filters").click()
    expect(page.locator(".row")).to_have_count(2)
    expect(page.locator("#query")).to_be_focused()
    expect(page.locator("#filter-name")).to_have_text("All statuses")
    page.get_by_role("button", name="Keyboard shortcuts").click()
    expect(page.get_by_role("dialog")).to_contain_text("Search tasks")
    assert not drafts


def test_activity_keeps_keyboard_position_when_new_tasks_arrive(page, site):
    root, store, drafts, state = site
    for index in range(12):
        store.record_run(
            AuditRunRecord(run_id=str(index), command=f"Task {index}", status="COMPLETED")
        )
    page.goto(root)
    rows = page.locator(".row")
    expect(rows).to_have_count(10)
    page.get_by_role("button", name="Show more").click()
    expect(rows.nth(10)).to_be_focused()
    original = rows.nth(10).get_attribute("data-task-id")
    state["active"] = AuditRunRecord(run_id="live", command="New task").model_dump()
    expect(rows).to_have_count(13, timeout=6000)
    expect(rows.nth(11)).to_have_attribute("data-task-id", original)
    expect(rows.nth(11)).to_be_focused()
    assert not drafts


def test_artwork_impulse_ripple_and_scroll_settle(page, site):
    root, _, drafts, _ = site
    page.set_viewport_size({"width": 1280, "height": 760})
    page.emulate_media(reduced_motion="no-preference")
    page.goto(root)
    art = page.locator("#particles")
    expect(art).to_be_visible()
    # The impulse should move the lower piece even though we only touch the
    # upper piece. Also check the image revealed behind it, on its own layer.
    page.evaluate("""() => {
        window.opacityAt = (selector, u, v) => {
            const c = document.querySelector(selector);
            const data = c.getContext('2d').getImageData(
                c.width * u - 5, c.height * v - 5, 10, 10
            ).data;
            let sum = 0;
            for (let i = 3; i < data.length; i += 4) sum += data[i];
            return sum / 100;
        };
        // Sample from the first frame of the click. A slow round trip back
        // to the test runner can otherwise miss the brief spring displacement.
        document.querySelector('#particles').addEventListener('pointerdown', () => {
            window.minPiece = 255;
            window.maxRipple = 0;
            function measure() {
                window.minPiece = Math.min(minPiece, opacityAt('#particles', .5, .52));
                window.maxRipple = Math.max(maxRipple, opacityAt('#liquid', .5, .32));
                if (minPiece >= 140 || maxRipple <= 40) requestAnimationFrame(measure);
            }
            requestAnimationFrame(measure);
        }, {once: true});
    }""")
    initial = page.evaluate("opacityAt('#particles', .5, .52)")
    assert initial > 220
    box = art.bounding_box()
    page.mouse.move(box["x"] + box["width"] / 2, box["y"] + box["height"] * 0.28)
    page.mouse.down()
    page.wait_for_function("() => window.minPiece < 140 && window.maxRipple > 40")
    page.mouse.up()
    page.mouse.move(0, 0)
    page.wait_for_function(
        "value => opacityAt('#particles', .5, .52) === value", arg=initial
    )
    page.wait_for_function("() => opacityAt('#liquid', .5, .32) === 0")
    page.mouse.wheel(0, 280)
    page.wait_for_function("""() =>
        document.querySelector('.stage').style.transform.includes('rotateX') &&
        document.querySelector('.tile').style.getPropertyValue('--pinch') !== ''
    """)
    page.wait_for_function("""() =>
        !document.querySelector('.stage').style.transform &&
        !document.querySelector('.tile').style.getPropertyValue('--pinch')
    """)
    page.emulate_media(reduced_motion="reduce")
    page.mouse.wheel(0, -280)
    page.wait_for_function("() => scrollY === 0")
    expect(page.locator(".stage")).to_have_css("transform", "none")
    expect(art).to_be_hidden()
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
    page.locator("#save-info summary").click()
    page.locator("#save").click()
    page.reload()
    page.locator("#saved").click()
    page.get_by_text("Launch Paint").click()
    page.locator("#command").fill("Open Paint")
    page.locator("#save-info summary").click()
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


@pytest.mark.parametrize("width,height", [(1366, 768), (1440, 900)])
def test_workflow_names_above_fold_on_laptops(page, site, width, height):
    root, _, drafts, _ = site
    page.set_viewport_size({"width": width, "height": height})
    page.goto(root)
    page.evaluate("document.fonts.ready")
    names = page.locator(".tile strong")
    expect(names).to_have_count(6)
    for name in names.all()[:3]:
        expect(name).to_be_in_viewport(ratio=1)
    page.get_by_role("link", name="Show workflows").click()
    for name in names.all():
        expect(name).to_be_in_viewport(ratio=1)
    assert not drafts


def test_inspector_selection_tracks_filter_and_keyboard(page, site):
    root, store, drafts, _ = site
    page.set_viewport_size({"width": 1100, "height": 780})
    for i, status in enumerate(["COMPLETED", "FAILED"]):
        store.record_run(
            AuditRunRecord(
                run_id=f"entry-{i}",
                command="Desktop task",
                created_at_utc=f"2026-02-12T12:12:0{i}Z",
                status=status,
            )
        )
    store.record_step(
        AuditStepRecord(
            run_id="entry-0", step_id="read", intent="Read total",
            action_type="read", latency_ms=18,
        )
    )
    page.goto(root)
    inspector = page.get_by_role("complementary", name="Run details")
    rows = page.locator(".row")
    expect(inspector).to_contain_text("No steps recorded")
    expect(page.locator(".day")).to_have_count(1)
    times = rows.locator("time").all_text_contents()
    assert len(set(times)) == 2
    row = rows.first.bounding_box()
    assert inspector.bounding_box()["x"] >= row["x"] + row["width"]
    expect(inspector).to_have_css("position", "sticky")
    rows.first.press("ArrowDown")
    expect(rows.last).to_be_focused()
    expect(inspector).to_contain_text("Read total")
    page.get_by_role("button", name="Newer run").click()
    expect(rows.first).to_have_attribute("aria-pressed", "true")
    expect(inspector).to_contain_text("No steps recorded")
    page.locator("#status").select_option("completed")
    expect(inspector).to_contain_text("18 ms")
    page.locator("#query").fill("missing")
    expect(inspector).to_be_hidden()
    page.get_by_text("Clear filters").click()
    expect(inspector).to_be_visible()
    page.locator("#saved").click()
    expect(inspector).to_be_hidden()
    assert not drafts


def test_mobile_run_details_and_resize_never_replace_a_draft(page, site):
    root, store, drafts, _ = site
    store.record_run(AuditRunRecord(run_id="run", command="Desktop task", status="FAILED"))
    page.set_viewport_size({"width": 320, "height": 740})
    page.goto(root)
    expect(page.locator("#inspector")).to_be_hidden()
    expect(page.locator(".row > svg")).to_be_visible()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator(".row").click()
    expect(page.get_by_role("dialog")).to_contain_text("No steps recorded")
    page.set_viewport_size({"width": 1280, "height": 720})
    expect(page.get_by_role("dialog")).to_be_hidden()
    expect(page.locator("#inspector")).to_be_visible()
    page.locator("#add-task").click()
    page.locator("#command").fill("Open Calculator")
    page.set_viewport_size({"width": 390, "height": 800})
    page.set_viewport_size({"width": 1024, "height": 800})
    expect(page.locator("#command")).to_have_value("Open Calculator")
    # Changes coalesced into one frame can both report the final desktop width.
    # Wait until the browser has processed them before checking the draft.
    for _ in range(5):
        page.set_viewport_size({"width": 899, "height": 800})
        page.set_viewport_size({"width": 901, "height": 800})
        page.evaluate("new Promise(done => requestAnimationFrame(() => requestAnimationFrame(done)))")
        expect(page.get_by_role("dialog", name="New task")).to_be_visible()
        expect(page.locator("#command")).to_have_value("Open Calculator")
    assert not drafts


def test_recurring_task(page, site):
    root, store, drafts, _ = site
    page.goto(root)
    page.locator("#new").click()
    page.locator("#command").fill("Open Calculator")
    page.locator("#repeat").select_option("custom")
    page.locator("#days").fill("3")
    page.locator("#start").fill("2099-04-01")
    page.locator("#at").fill("09:30")
    page.locator("#editor .primary").click()
    expect(page.locator("dialog")).not_to_be_visible()
    assert not drafts
    assert store.schedules()[0][1].days == 3
    page.reload()
    page.locator("#scheduled").click()
    expect(page.locator(".row")).to_contain_text("Open Calculator")
    page.get_by_text("Stop repeating").click()
    expect(page.locator(".badge")).to_have_text("Cancelled")
    assert not store.schedules()
    assert page.request.post(root + "/api/schedules/list", data={}).status == 403


def test_messaging_media_and_app_shortcuts(page, site):
    from taskdive.agents.personal import ScheduledCommand
    from taskdive.enclave import PIIEnclave

    root, _, drafts, _ = site
    page.goto(root)
    expect(page.locator("footer")).not_to_contain_text("Runs on this PC")
    assert page.request.post(root + "/api/apps", data={}).status == 403
    page.locator(".tile.apps").click()
    page.locator(".app-choice", has_text="WhatsApp").click()
    page.locator(".app-choice", has_text="Paint").click()
    page.locator("#shortcut-tools summary").click()
    page.locator("#shortcut-name").fill("Morning desk")
    page.locator("#make-shortcut").click()
    expect(page.locator("dialog")).not_to_be_visible()
    assert drafts.pop() == "When I say Morning desk, Open WhatsApp and Paint"
    page.locator(".tile.apps").click()
    page.locator(".app-choice", has_text="WhatsApp").click()
    page.locator(".app-choice", has_text="Paint").click()
    page.locator("#editor .primary").click()
    expect(page.locator("dialog")).not_to_be_visible()
    steps = ScheduledCommand(drafts.pop()).plan(PIIEnclave())
    assert [step.value for step in steps] == ["whatsapp", "paint"]
    page.locator(".tile.whatsapp").click()
    page.locator("#chat-type").select_option("Group")
    page.locator("#chat-app").select_option("WhatsApp Web")
    page.locator("#recipient").fill("Blue Team Lab")
    page.locator("#command").fill("Meet at 3")
    page.locator("#editor .primary").click()
    expect(page.locator("dialog")).not_to_be_visible()
    msg = ScheduledCommand(drafts.pop()).plan(PIIEnclave())[0]
    assert msg.group and msg.web and msg.recipient == "Blue Team Lab" and msg.text == "Meet at 3"
    page.locator(".tile.email").click()
    page.locator("#address").fill("alex@example.com")
    page.locator("#subject").fill("Schedule")
    page.locator("#command").fill("See you at 4!")
    page.locator("#editor .primary").click()
    expect(page.locator("dialog")).not_to_be_visible()
    mail = ScheduledCommand(drafts.pop()).plan(PIIEnclave())[0]
    assert (mail.recipient, mail.subject, mail.text) == ("alex@example.com", "Schedule", "See you at 4!")
    page.locator(".tile.media").click()
    page.locator("#command").fill("jazz piano")
    page.locator("#editor .primary").click()
    expect(page.locator("dialog")).not_to_be_visible()
    video = ScheduledCommand(drafts.pop()).plan(PIIEnclave())[0]
    assert (video.app, video.title) == ("YouTube", "jazz piano")


def test_one_time_widget_schedule(page, site):
    from datetime import datetime

    root, store, drafts, _ = site
    page.goto(root)
    page.locator(".tile.whatsapp").click()
    page.locator("#recipient").fill("Alex Smith")
    page.locator("#command").fill("Hi")
    page.locator("#when").select_option("later")
    page.locator("#start").fill("2099-06-02")
    page.locator("#at").fill("13:00")
    page.locator("#editor .primary").click()
    expect(page.locator("dialog")).not_to_be_visible()
    expect(page.locator("#scheduled span")).to_have_text("1")
    expect(page.locator("#recurring span")).to_have_text("0")
    assert not drafts
    now = datetime(2099, 6, 2, 13)
    assert store.claim_draft(now) == 'Send "Hi" to Alex Smith on WhatsApp'
    assert store.claim_draft(now) is None
    assert not store.schedules()
