"""Exercise Studio over loopback with the same HTML, assets and CSP users receive."""

import json
import socket
import threading
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

import pytest
import uvicorn
from playwright.sync_api import expect

from taskdive.memory.store import AuditRunRecord, AuditStepRecord, TaskDiveMemoryStore
from web.app import create_studio_app
from web.preview import RUNS, app


@contextmanager
def serve_studio(app):
    config = uvicorn.Config(app, log_level="error", ws="none", lifespan="off")
    server = uvicorn.Server(config)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        thread = threading.Thread(
            target=server.run, kwargs={"sockets": [listener]}, daemon=True
        )
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                assert thread.is_alive() and time.monotonic() < deadline
                time.sleep(0.01)
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(timeout=5)


@pytest.fixture(scope="module")
def studio():
    with serve_studio(app) as url:
        yield url


@pytest.mark.parametrize("width", [360, 768, 1024, 1440])
def test_layouts_and_assets_stay_local(page, studio, width):
    page.set_viewport_size({"width": width, "height": 800})
    requests, failures = [], []
    page.on("request", lambda request: requests.append(request.url))
    page.on("requestfailed", lambda request: failures.append(request.url))
    page.on(
        "response",
        lambda response: (
            failures.append(response.url) if response.status >= 400 else None
        ),
    )
    for path in ["/", "/audit", "/sandbox", "/design", "/hud", "/hud/approval", "/privacy"]:
        response = page.goto(studio + path)
        assert response.ok
        assert "connect-src 'none'" in response.headers["content-security-policy"]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth"), path
        expect(page.locator("h1")).to_be_visible()
    assert all(url.startswith(studio + "/") for url in requests)
    assert not failures


def test_approval_pill_sample_styles_and_validation(page, studio):
    page.goto(studio + "/workflows")
    page.get_by_role("link", name="Approval Pill").click()
    samples = page.get_by_role("navigation", name="Approval Pill samples")
    pill = page.get_by_role("region", name="Approval Pill")
    for label, tier, color in [
        ("Read only", "SAFE_READ", "rgb(8, 102, 80)"),
        ("Reversible", "REVERSIBLE_UI", "rgb(45, 80, 172)"),
        ("Approval required", "EXTERNAL_COMMIT", "rgb(148, 59, 11)"),
    ]:
        samples.get_by_role("link", name=label, exact=True).click()
        expect(pill).to_have_attribute("data-risk-tier", tier)
        expect(pill).to_have_css("border-top-color", color)
        expect(pill.locator(".badge")).to_have_text(label)
        if tier != "EXTERNAL_COMMIT":
            expect(pill.locator(".approval-pill__actions")).to_have_count(0)
    expect(pill.locator("kbd")).to_have_text(["Esc", "E", "Enter"])
    expect(pill.locator("kbd").first).to_have_css("border-bottom-width", "2px")

    for label, state, color in [
        ("Editing", "editing", "rgb(66, 71, 218)"),
        ("Invalid edit", "invalid", "rgb(176, 40, 67)"),
        ("Valid edit", "valid", "rgb(8, 102, 80)"),
    ]:
        samples.get_by_role("link", name=label, exact=True).click()
        field = pill.get_by_role("textbox", name="Edit masked payload")
        expect(field).to_have_attribute("aria-invalid", str(state == "invalid").lower())
        expect(field).to_have_css("border-top-color", color)
        expect(pill.locator(f".validation-indicator--{state}")).to_be_visible()
        expect(pill.locator(".approval-pill__actions")).to_have_attribute("inert", "")
        disabled = pill.locator(".approval-pill__btn--approve").get_attribute("disabled")
        assert (disabled is not None) == (state != "valid")


def test_queue_selection_and_recovery_branch(page, studio):
    page.goto(studio + "/workflows")
    page.locator("#filter").select_option(label="Recovered")
    expect(page.locator("#run-detail h2")).to_have_text("Expense reconciliation")
    expect(page.locator(".run-row:visible")).to_have_count(1)
    page.locator("#filter").select_option("")
    expect(page.locator(".run-row:visible")).to_have_count(3)
    page.get_by_text("Open audit").click()
    page.get_by_text("Restore ledger focus").click()
    expect(page.locator("#step-detail")).to_contain_text("FOCUS_LOSS")
    page.get_by_text("View frame").click()
    expect(page.locator("#seek")).to_have_value("2")
    expect(page.locator(".sample-window:visible")).to_contain_text("Expenses")


@pytest.mark.parametrize("width", [360, 1440])
def test_workflow_table_search_status_and_keyboard_selection(page, studio, width):
    page.set_viewport_size({"width": width, "height": 850})
    page.goto(studio + "/workflows")
    table = page.get_by_role("table", name="Workflow runs")
    search = page.get_by_role("searchbox", name="Search")
    detail = page.get_by_role("region", name="Selected run")
    search.fill("  SPREADSHEET td-103 ")
    expect(page.locator("#workflow-count")).to_have_text("1 run")
    expect(detail.get_by_role("heading", name="Expense reconciliation")).to_be_visible()
    page.locator("#filter").select_option(label="Completed")
    expect(page.get_by_text("No matching runs")).to_be_visible()
    expect(detail).to_be_hidden()
    expect(table).to_be_hidden()
    page.get_by_role("button", name="Clear filters").click()
    expect(search).to_be_focused()
    expect(table.get_by_role("row")).to_have_count(4)
    link = table.get_by_role("link", name="Arrange workspace", exact=False)
    link.focus()
    page.keyboard.press("Enter")
    expect(detail).to_be_focused()
    expect(link).to_have_attribute("aria-current", "true")
    expect(detail.get_by_role("progressbar")).to_have_attribute("value", "4")
    expect(detail).to_contain_text("Unmeasured")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    if width == 360:
        assert detail.bounding_box()["y"] > table.bounding_box()["y"]
    page.reload()
    expect(detail.get_by_role("heading", name="Arrange workspace")).to_be_visible()


def test_workflow_ledger_empty_refresh_and_retry(page):
    store = TaskDiveMemoryStore(":memory:")
    try:
        with serve_studio(create_studio_app(memory_store=store, traces_dir=None)) as url:
            page.goto(url + "/workflows")
            page.set_viewport_size({"width": 360, "height": 800})
            expect(page.get_by_text("No ledger runs yet")).to_be_visible()
            expect(page.get_by_role("heading", name="Simulation queue")).to_have_count(0)
            source = page.get_by_label("Source", exact=True)
            source.select_option("sample")
            expect(page.get_by_role("region", name="Selected run")).to_contain_text("Recorded example")
            source.select_option("ledger")
            expect(page.get_by_text("No ledger runs yet")).to_be_visible()
            response = page.request.post(
                url + "/api/runs",
                data={"run_id": "LED-01", "command": "Check account", "status": "RUNNING"},
            )
            assert response.status == 201
            refresh = page.get_by_role("button", name="Refresh runs")
            refresh.click()
            detail = page.get_by_role("region", name="Selected run")
            expect(detail).to_contain_text("Running")
            expect(detail).to_contain_text("No steps recorded")
            expect(detail).to_contain_text("Unmeasured")
            store.record_run(AuditRunRecord(
                run_id="LED-01", command="Check account", status="COMPLETED",
                metadata={"elapsed_ms": 47.5},
            ))
            store.record_step(AuditStepRecord(
                run_id="LED-01", step_id="verify", intent="Read ledger total",
                action_type="read", risk_tier="SAFE_READ", ground_source="UIA_FAST_PATH",
                latency_ms=18,
            ))

            def abort_refresh(route):
                expect(page.locator("#workflow-snapshot")).to_have_attribute("aria-busy", "true")
                expect(page.locator("#workflow-refresh-message")).to_have_text("Refreshing runs…")
                route.abort()

            page.route("**/workflows?run=LED-01", abort_refresh, times=1)
            refresh.click()
            expect(page.locator("#workflow-refresh-message")).to_contain_text("last snapshot")
            expect(detail).to_contain_text("Running")
            refresh.click()
            expect(page.locator("#workflow-refresh-message")).to_have_text("Runs updated.")
            expect(detail).to_contain_text("Completed")
            expect(detail).to_contain_text("47.5 ms")
            expect(detail).to_contain_text("Read ledger total")
            expect(detail).to_contain_text("Read only")
            expect(detail).to_contain_text("UIA")
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    finally:
        store.close()


def test_audit_recovery_attempts_rejoin_the_timeline(page, studio):
    page.set_viewport_size({"width": 360, "height": 800})
    page.goto(studio + "/audit?run=ledger&step=1")
    page.get_by_role("link", name="Recovery branch FOCUS_LOSS").click()
    branch = page.locator("#recovery-branch")
    expect(branch.locator(".attempts li")).to_have_count(2)
    expect(branch.locator(".attempts li").first).to_contain_text("Retry")
    expect(branch.locator(".attempts li").last).to_contain_text("Verified")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    branch.get_by_role("link", name="Resume at step 3 · Compare amounts").click()
    expect(page.locator("#step-title")).to_have_text("Compare amounts")
    expect(page.locator("#step-detail .route")).to_have_text("Tier 2 · Vision crop")
    expect(page.locator(".timeline [aria-current=step]")).to_contain_text(
        "Compare amounts"
    )
    assert "step=3" in urlsplit(page.url).query


@pytest.mark.parametrize("width", [320, 768, 1180, 1440])
def test_audit_filters_drawers_and_focus(page, studio, width):
    page.set_viewport_size({"width": width, "height": 850})
    page.emulate_media(reduced_motion="reduce")
    page.goto(studio + "/audit?run=invoice&step=4")
    search = page.get_by_role("searchbox", name="Search steps")
    search.fill("pdf invoice")
    expect(page.locator("#audit-count")).to_have_text("1 of 4 steps")
    expect(page.locator(".timeline li:visible")).to_contain_text("Read invoice total")
    expect(page.locator("#audit-outside-filter")).to_be_visible()
    page.get_by_label("Risk", exact=True).select_option("EXTERNAL_COMMIT")
    expect(page.get_by_text("No steps match these filters.")).to_be_visible()
    page.get_by_role("button", name="Reset filters").click()
    expect(search).to_be_focused()
    expect(search).to_have_css("outline-width", "3px")
    page.get_by_label("Grounding", exact=True).select_option("Vision")
    expect(page.locator(".timeline li:visible")).to_have_count(1)
    expect(page.locator(".timeline .run-row:visible")).to_have_css("transition-duration", "0s, 0s")
    page.get_by_role("button", name="Reset filters").click()
    details = page.get_by_text("Step details", exact=True)
    details.press("Enter")
    expect(page.get_by_text("Visible value", exact=True)).to_be_hidden()
    details.press("Space")
    expect(page.get_by_text("Visible value", exact=True)).to_be_visible()
    json_drawer = page.get_by_text("Masked JSON", exact=True)
    json_drawer.press("Enter")
    body = page.locator("#audit-step-json")
    expect(body).to_be_visible()
    data = json.loads(body.inner_text())
    assert data["masked"] == "[EMAIL_1]"
    assert data["latency_ms"] == 16
    assert "original" not in data
    assert urlsplit(page.url).query == "run=invoice&step=4"
    assert "billing@example.test" not in page.content()
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_ledger_audit_uses_recorded_telemetry_and_excludes_raw_detail(page):
    store = TaskDiveMemoryStore(":memory:")
    try:
        store.record_run(AuditRunRecord(
            run_id="LED-41", command="Reconcile accounts", window_title="Ledger",
            status="COMPLETED", cloud_egress_kb=2.25,
            metadata={"elapsed_ms": 58.75, "secret": "private@example.test"},
        ))
        store.record_run(AuditRunRecord(run_id="LED-42", command="Awaiting steps"))
        store.record_step(AuditStepRecord(
            run_id="LED-41", step_id="verify", intent="Check operator@example.test",
            action_type="read", risk_tier="SAFE_READ", ground_source="EPISODIC_CACHE",
            latency_ms=27.5, passed=False, roi_ssim=0.72,
            detail={"raw_payload": "payload@example.test", "recovery_attempts": 2,
                    "recovery_applied": "FOCUS_LOSS (secret@example.test)"},
        ))
        with serve_studio(create_studio_app(memory_store=store, traces_dir=None)) as url:
            page.goto(url + "/audit?run=LED-41")
            telemetry = page.get_by_role("term").all_text_contents()
            assert "Cloud egress" in telemetry
            details = page.locator("#step-detail")
            expect(details).to_contain_text("Check [EMAIL]")
            expect(page.locator(".audit-metrics")).to_contain_text("27.5 ms")
            expect(page.locator(".audit-metrics")).to_contain_text("58.75 ms elapsed")
            expect(page.locator(".audit-metrics")).to_contain_text("2.25 KB")
            expect(details).to_contain_text("Recovery cache")
            expect(details).to_contain_text("Not verified")
            expect(details).to_contain_text("0.720")
            expect(details).to_contain_text("FOCUS_LOSS")
            page.get_by_text("Masked JSON", exact=True).click()
            data = json.loads(page.locator("#audit-step-json").inner_text())
            assert data["roi_ssim"] == 0.72 and data["verified"] is False
            assert data["recovery_attempts"] == 2
            assert "@example.test" not in page.content()
            expect(page.locator(".audit-frames")).to_have_count(0)
            page.goto(url + "/audit?run=LED-42")
            expect(page.get_by_text("No steps recorded")).to_be_visible()
            expect(page.get_by_text("Unmeasured", exact=False)).to_be_visible()
            page.goto(url + "/audit?run=missing")
            expect(page.get_by_role("alert")).to_contain_text("This run is unavailable")
            page.goto(url + "/audit?run=invoice&step=4")
            expect(page.locator("#audit-compare")).to_have_js_property("naturalWidth", 640)
    finally:
        store.close()


def test_audit_reports_frame_error_and_switches_back_to_masked(page, studio):
    page.goto(studio + "/audit")
    page.route("**/audit/frame/invoice/4/delta", lambda route: route.abort(), times=1)
    page.get_by_role("button", name="ROI delta").click()
    expect(page.locator("#frame-context")).to_contain_text("could not load")
    expect(page.locator("#roi-legend")).to_be_hidden()
    page.get_by_role("button", name="Token-masked").click()
    expect(page.locator("#frame-context")).to_contain_text("outline marks the target")


def test_command_preset_opens_the_matching_hud(page, studio):
    page.goto(studio + "/workflows")
    page.get_by_label("Sample command").select_option("draft")
    page.keyboard.press("Control+Space")
    expect(page.locator("#command")).to_have_value("Draft reminder for [INVOICE_ID_1]")


def test_audit_frames_are_masked_until_requested_and_show_roi_score(page, studio):
    page.set_viewport_size({"width": 360, "height": 800})
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(studio + "/audit?run=invoice&step=3")
    comparison = page.locator("#audit-compare")
    expect(comparison).to_have_attribute("src", "/audit/frame/invoice/3/masked")
    assert not any(url.endswith("/raw") for url in requests)
    with page.expect_response("**/audit/frame/invoice/3/raw") as response:
        page.get_by_role("button", name="Raw comparison").click()
    assert response.value.headers["cache-control"] == "no-store"
    expect(page.locator("#reference-caption")).to_have_text("After · Token-masked")
    page.keyboard.press("Escape")
    expect(comparison).to_have_attribute("src", "/audit/frame/invoice/3/masked")
    with page.expect_response("**/audit/frame/invoice/3/delta") as response:
        page.get_by_role("button", name="ROI delta").click()
    assert response.value.headers["content-type"] == "image/png"
    score = page.locator("#roi-legend .badge")
    assert float(score.inner_text().split()[-1]) < 1.0
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.goto(studio + "/audit?run=invoice&step=2")
    page.get_by_role("button", name="ROI delta").click()
    expect(score).to_have_text("ROI SSIM 1.000")


def test_replay_seek_mask_and_audit_return(page, studio):
    page.goto(studio + "/sandbox")
    page.locator("#seek").press("End")
    expect(page.locator(".masked:visible")).to_have_text("[EMAIL_1]")
    expect(page.locator("#next")).to_be_disabled()
    page.locator("#mask").click()
    expect(page.locator(".original:visible")).to_have_text("billing@example.test")
    page.locator("#mask").click()
    page.locator("#prev").click()
    page.get_by_text("Inspect step").click()
    expect(page.locator("#step-detail h2")).to_have_text("Prepare reminder")
    expect(page.locator("body")).not_to_contain_text("billing@example.test")
    page.get_by_text("Replay step").click()
    expect(page.locator("#seek")).to_have_value("3")


def test_replay_stops_and_restarts_without_approving(page, studio):
    page.clock.install()
    page.goto(studio + "/sandbox?run=invoice&step=3")
    page.locator("#play").click()
    page.clock.fast_forward(2000)
    expect(page.locator("#seek")).to_have_value("4")
    expect(page.locator("#play")).to_have_text("Play")
    expect(page.locator(".explanation .badge:visible")).to_have_text(
        "Approval required"
    )
    page.locator("#play").click()
    expect(page.locator("#seek")).to_have_value("1")
    page.locator("#play").click()
    page.clock.fast_forward(4000)
    expect(page.locator("#seek")).to_have_value("1")


def test_sandbox_scrub_keeps_grounding_and_audit_in_sync(page, studio):
    page.set_viewport_size({"width": 360, "height": 800})
    page.goto(studio + "/sandbox?run=invoice&step=1")
    surface = page.locator(".sample-window:visible")
    expect(surface.locator(".grounding-label")).to_have_text("UIA element")
    expect(surface.locator(".outline span")).to_have_text("AR target")
    page.locator("#seek").press("ArrowRight")
    expect(surface.locator(".grounding-label")).to_have_text("VLM crop")
    expect(page.locator("#grounding-route")).to_have_text("Tier 2 · VLM crop")
    expect(page.locator("#grounding-target")).to_have_text("PDF viewer / Balance due")
    expect(page.locator("#seek")).to_have_attribute(
        "aria-valuetext", "Step 2 of 4 · Read invoice total"
    )
    assert (
        surface.locator(".grounding-region").evaluate(
            "(el) => getComputedStyle(el).borderTopStyle"
        )
        == "dashed"
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.reload()
    expect(page.locator("#seek")).to_have_value("2")
    page.get_by_role("link", name="Inspect step").click()
    expect(page.locator("#step-title")).to_have_text("Read invoice total")


def test_recorded_recovery_repeat_and_seek(page, studio):
    page.clock.install(time="2026-01-01T10:00:00Z")
    page.clock.pause_at("2026-01-01T10:01:00Z")
    page.goto(studio + "/sandbox?run=ledger&step=2")
    event = page.locator("[data-recovery-event]:visible")
    replay = page.get_by_role("button", name="Replay recovery")
    for _ in range(2):
        replay.click()
        expect(event).to_contain_text("FOCUS_LOSS")
        page.clock.run_for(1500)
        expect(event).to_contain_text("Attempt 1 · Retry")
        page.clock.run_for(1500)
        expect(event).to_contain_text("Attempt 2 · Verified")
        expect(page.locator("#seek")).to_have_value("2")
    replay.click()
    page.locator("#next").click()
    page.clock.run_for(4000)
    expect(event).to_have_count(0)
    expect(page.locator("#seek")).to_have_value("3")


def test_sandbox_redaction_slider_reloads_for_the_selected_step(page, studio):
    page.set_viewport_size({"width": 360, "height": 800})
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    page.goto(studio + "/sandbox?run=invoice&step=3")
    slider = page.get_by_role("slider", name="Reveal raw sample")
    raw = page.locator("#diff-raw")
    expect(raw).to_be_hidden()
    assert not any(url.endswith("/raw") for url in requests)
    with page.expect_response("**/audit/frame/invoice/3/raw"):
        slider.press("End")
    expect(raw).to_be_visible()
    slider.press("ArrowLeft")
    expect(slider).to_have_attribute("aria-valuetext", "99% raw sample")
    expect(page.locator("#diff-divider")).to_be_visible()
    slider.press("Escape")
    expect(raw).to_be_hidden()
    page.locator("#seek").press("ArrowRight")
    expect(slider).to_have_value("0")
    expect(page.locator("#diff-step")).to_have_text("Step 4 · Review send")
    expect(page.locator("#diff-masked")).to_have_attribute(
        "src", "/audit/frame/invoice/4/masked"
    )
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_sandbox_impact_calculates_and_handles_invalid_inputs(page, studio):
    page.goto(studio + "/sandbox")
    cost = page.locator("#impact-cost")
    hours = page.locator("#impact-hours")
    expect(cost).to_have_text("$8.00")
    expect(hours).to_have_text("5 h")
    page.get_by_label("Runs per month").fill("60")
    page.get_by_label("Cloud calls per run").fill("2")
    page.get_by_label("USD per cloud call").fill("0.25")
    page.get_by_label("Review minutes per run").fill("5")
    expect(cost).to_have_text("$30.00")
    expect(hours).to_have_text("-1 h")
    page.get_by_label("Review minutes per run").fill("-1")
    expect(cost).to_have_text("—")
    expect(hours).to_have_text("—")


@pytest.mark.parametrize("key", RUNS)
def test_all_trace_links_have_matching_content(page, studio, key):
    page.goto(studio + "/sandbox")
    page.locator(f'[data-trace="{key}"]').click()
    expect(page.locator(f'[data-trace="{key}"]')).to_have_attribute(
        "aria-current", "true"
    )
    for index, step in enumerate(RUNS[key]["steps"], 1):
        page.locator(f'[data-step="{index}"]').click()
        expect(page.locator(".masked:visible")).to_have_text(step["masked"])
        expect(page.locator(".explanation .badge:visible")).to_have_attribute(
            "data-risk", step["risk"]
        )
        assert f"step={index}" in urlsplit(page.url).query


def test_replay_speed_and_independent_grounding_layers(page, studio):
    page.clock.install(time="2026-01-01T10:00:00Z")
    page.clock.pause_at("2026-01-01T10:01:00Z")
    page.goto(studio + "/sandbox")
    page.get_by_role("checkbox", name="UIA").uncheck()
    expect(page.locator(".sample-window:visible .grounding-label")).to_be_hidden()
    expect(page.locator(".sample-window:visible .outline span")).to_be_visible()
    page.get_by_role("button", name="Play", exact=True).click()
    page.get_by_label("Speed").select_option("2")
    page.clock.run_for(900)
    expect(page.locator("#seek")).to_have_value("2")
    expect(page.locator(".sample-window:visible .grounding-label")).to_have_text(
        "VLM crop"
    )
    page.get_by_role("checkbox", name="VLM").uncheck()
    expect(page.locator(".sample-window:visible .grounding-label")).to_be_hidden()
    page.get_by_role("checkbox", name="AR target").uncheck()
    expect(page.locator(".sample-window:visible .outline span")).to_be_hidden()
    page.get_by_role("button", name="Pause", exact=True).click()
    page.clock.run_for(3600)
    expect(page.locator("#seek")).to_have_value("2")
    page.locator("#next").click()
    expect(page.locator("#seek")).to_have_value("3")
    expect(page.locator(".sample-window:visible .grounding-label")).to_be_hidden()


@pytest.fixture(scope="module")
def hosted_replay():
    with serve_studio(create_studio_app()) as url:
        yield url


@pytest.mark.parametrize("width", [320, 768, 1440])
def test_hosted_replay_cards_and_scrubbed_frames(page, hosted_replay, width):
    page.set_viewport_size({"width": width, "height": 800})
    failures = []
    page.on(
        "response",
        lambda response: (
            failures.append(response.url) if response.status >= 400 else None
        ),
    )
    page.goto(hosted_replay + "/sandbox")
    cards = page.locator(".trace-card")
    expect(cards).to_have_count(3)
    expect(page.locator(".trace-card[aria-current=true]")).to_have_count(1)
    page.get_by_role("link", name="Spreadsheet Reconciliation", exact=False).click()
    expect(page.locator('[data-trace="spreadsheet_reconciliation"]')).to_have_attribute(
        "aria-current", "true"
    )
    frame = page.locator(".bundle-frame:visible")
    expect(frame.locator(".bundle-target")).to_be_visible()
    expect(frame.locator("img")).to_have_attribute(
        "src", "/api/sandbox/traces/spreadsheet_reconciliation/steps/1/frame"
    )
    page.locator("#seek").press("End")
    expect(frame.locator("img")).to_have_attribute(
        "src", "/api/sandbox/traces/spreadsheet_reconciliation/steps/3/frame"
    )
    expect(page.get_by_text("The recorded checkpoint was approved.")).to_be_visible()
    expect(page.locator("#diff-split")).to_have_count(0)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert not failures


def test_hosted_replay_handles_empty_bundle_and_missing_frame(page):
    with serve_studio(create_studio_app(traces_dir=None)) as url:
        page.goto(url + "/sandbox")
        expect(page.get_by_role("heading", name="No replay traces")).to_be_visible()
        expect(page.locator("#play")).to_have_count(0)
        assert page.request.post(
            url + "/api/sandbox/traces",
            data={"bundle_id": "empty", "run_id": "sample", "title": "Empty demo"},
        ).ok
        page.reload()
        expect(page.get_by_role("heading", name="No steps recorded")).to_be_visible()
        assert page.request.post(
            url + "/api/sandbox/traces",
            data={
                "bundle_id": "no-frame",
                "run_id": "example",
                "title": "Missing screenshot",
                "steps": [
                    {
                        "step_index": 1,
                        "step_id": "read",
                        "intent": "Read example",
                        "action_type": "read",
                    }
                ],
            },
        ).ok
        page.reload()
        page.get_by_role("link", name="Missing screenshot", exact=False).click()
        expect(page.get_by_text("Frame unavailable", exact=True)).to_be_visible()
        expect(page.locator("#play")).to_be_disabled()
        expect(
            page.get_by_role("button", name="Read example", exact=False)
        ).to_be_visible()


def test_unknown_or_mutating_requests_are_rejected(page, studio):
    for path in ["/missing", "/audit?run=unknown", "/audit?step=0", "/sandbox?step=99"]:
        assert page.request.get(studio + path).status == 404
    assert page.request.post(studio + "/workflows").status == 405


def test_comparison_updates_both_frames_and_keeps_raw_hidden(page, studio):
    page.clock.install()
    page.goto(studio + "/privacy")
    page.clock.fast_forward(3100)
    raw = page.locator(".raw-view .document:visible")
    masked = page.locator(".masked-view .document:visible")
    expect(raw).to_contain_text("INV-105")
    expect(masked).to_contain_text("[INVOICE_ID_1]")
    expect(masked).not_to_contain_text("@example.test")
    for view in [raw, masked]:
        expect(view).to_contain_text("$258.40")
    page.locator("#toggle-raw").click()
    page.locator("#later").click()
    expect(raw).to_have_count(0)
    expect(masked).to_contain_text("$715.00")
    expect(page.locator("#play-state")).to_have_text("Paused")
    page.clock.fast_forward(5000)
    expect(masked).to_contain_text("$715.00")
    page.locator("#toggle-raw").click()
    page.locator("#frame").press("Home")
    expect(raw).to_contain_text("INV-104")


def test_comparison_respects_reduced_motion(page, studio):
    page.emulate_media(reduced_motion="reduce")
    page.goto(studio + "/workflows")
    page.get_by_role("link", name="Frame comparison").click()
    expect(page.locator("#play-state")).to_have_text("Paused")
    page.locator("#earlier").click()
    expect(page.locator("output")).to_have_text("Frame 3 of 3")


@pytest.fixture
def workflows(page, studio):
    page.clock.install(time="2026-01-01T10:00:00Z")
    page.clock.pause_at("2026-01-01T10:01:00Z")
    page.goto(studio + "/workflows")
    return page


def test_serial_queue_and_explicit_reapproval(workflows):
    page = workflows
    page.locator("#enqueue").click()
    expect(page.locator("#simulation-step")).to_have_text("Step 1 of 3")
    expect(page.locator("#simulation-meter")).to_have_attribute("value", "0")
    page.locator("#mode").select_option("read")
    page.locator("#enqueue").click()
    expect(page.locator("#runs li")).to_have_count(2)
    expect(page.locator("#runs li").last).to_contain_text("Queued")
    page.clock.run_for(2400)
    expect(page.locator("#checkpoint")).to_be_visible()
    expect(page.locator("#simulation-state")).to_have_text("Needs approval")
    expect(page.locator("#simulation-meter")).to_have_attribute("value", "2")
    expect(page.locator("#run-id")).to_have_text("SIM-01 · v1")
    expect(page.locator("#recipient")).to_have_text("[EMAIL_1]")
    page.clock.fast_forward(60000)
    expect(page.locator("#results li")).to_have_count(0)
    page.locator("#edit").click()
    expect(page.locator("#approve")).to_be_hidden()
    expect(page.locator("#resubmit")).to_be_disabled()
    text = "Please review [INVOICE_ID_1] today."
    page.locator("#revision").fill(text)
    page.locator("#revision").press("Control+Enter")
    expect(page.locator("#run-id")).to_have_text("SIM-01 · v2")
    expect(page.locator("#payload")).to_have_text(text)
    page.keyboard.press("Enter")
    page.clock.fast_forward(60000)
    expect(page.locator("#runs li").last).to_contain_text("Queued")
    page.locator("#approve").click()
    expect(page.locator("#checkpoint")).to_be_hidden()
    expect(page.locator("#runs li").first).to_contain_text("Verifying")
    page.clock.run_for(2500)
    expect(page.locator("#results li")).to_have_count(2)
    expect(page.locator("#results li").first).to_contain_text("$1,240.00")
    expect(page.locator("#results li").last).to_contain_text("Send simulated")
    expect(page.locator("#results")).not_to_contain_text(text)
    expect(page.locator("#queue-state")).to_have_text("Idle")
    expect(page.locator("#simulation-progress")).to_be_hidden()
    page.locator("#clear-history").click()
    expect(page.locator("#empty")).to_be_visible()


def test_workflow_validation_and_local_only_edits(workflows):
    page = workflows
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    valid = "Review [INVOICE_ID_1] on Monday."
    invalid = [
        " ",
        "Lost token",
        "Wrong [INVOICE_ID_2]",
        "Extra [INVOICE_ID_1] [INVOICE_ID_1]",
        "Mail [INVOICE_ID_1] to demo@example.test",
        "Call 1234567890 about [INVOICE_ID_1]",
        "Hidden \u202e[INVOICE_ID_1]",
        "<img> [INVOICE_ID_1]",
    ]
    for text in invalid:
        page.locator("#message").fill(text)
        expect(page.locator("#enqueue")).to_be_disabled()
    page.locator("#message").fill(valid)
    page.locator("#message").press("Enter")
    page.clock.run_for(2500)
    page.locator("#edit").click()
    for text in invalid:
        page.locator("#revision").fill(text)
        expect(page.locator("#resubmit")).to_be_disabled()
    page.locator("#edit").click()
    expect(page.locator("#payload")).to_have_text(valid)
    page.locator("#edit").click()
    page.locator("#revision").press("Escape")
    expect(page.locator("#results")).to_contain_text("Aborted")
    assert not requests
    assert page.evaluate("!localStorage.length && !sessionStorage.length")
    assert not urlsplit(page.url).query
    page.reload()
    expect(page.locator("#empty")).to_be_visible()


@pytest.mark.parametrize("width", [320, 1440])
def test_edit_survives_queue_and_sample_changes(workflows, width):
    page = workflows
    page.set_viewport_size({"width": width, "height": 800})
    page.locator("#enqueue").click()
    page.clock.run_for(2500)
    page.locator("#edit").click()
    page.locator("#revision").fill("Pending [INVOICE_ID_1]")
    page.locator("#mode").select_option("draft")
    page.locator("#enqueue").click()
    page.locator("#enqueue").click()
    page.get_by_role("button", name="Cancel SIM-02").click()
    page.locator("#filter").select_option(label="Recovered")
    expect(page.locator("#run-detail h2")).to_have_text("Expense reconciliation")
    page.locator("#filter").select_option("")
    page.locator('[data-run="notes"]').click()
    expect(page.locator("#run-detail h2")).to_have_text("Arrange workspace")
    expect(page.locator("#revision")).to_have_value("Pending [INVOICE_ID_1]")
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#abort").click()
    page.clock.run_for(2500)
    expect(page.locator("#results li")).to_have_count(3)
    expect(page.locator("#results li").first).to_contain_text("Draft prepared")
    expect(page.locator("#results li").last).to_contain_text("Canceled")


def test_queue_limits_stop_and_next_review(workflows):
    page = workflows
    for _ in range(8):
        page.locator("#enqueue").click()
    expect(page.locator("#enqueue")).to_be_disabled()
    page.get_by_role("button", name="Stop SIM-01").click()
    expect(page.locator("#enqueue")).to_be_enabled()
    page.clock.run_for(2500)
    expect(page.locator("#run-id")).to_have_text("SIM-02 · v1")
    page.locator("#approve").dblclick()
    page.clock.run_for(4200)
    expect(page.locator("#run-id")).to_have_text("SIM-03 · v1")
    expect(page.locator("#queue-state")).to_have_text("Needs approval")
    expect(page.locator("#results li")).to_have_count(2)
    page.locator("#abort").click()
    page.clock.run_for(2400)
    expect(page.locator("#run-id")).to_have_text("SIM-04 · v1")
