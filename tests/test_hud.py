from pathlib import Path

import pytest
from playwright.sync_api import expect

HUD = (Path(__file__).resolve().parents[1] / "web/prototypes/hud.html").as_uri()


def start(page, mode="send"):
    page.goto(HUD)
    page.locator(f'[data-mode="{mode}"]').click()
    page.keyboard.press("Control+Space")
    expect(page.locator("#command")).to_be_focused()
    page.keyboard.press("Enter")
    expect(page.locator("#attachment")).to_have_class("row target active")
    page.keyboard.press("Enter")


def review(page):
    start(page)
    expect(page.locator("#message")).to_have_class("target active")
    page.keyboard.press("Enter")
    expect(page.locator("#send")).to_have_class("target active")
    expect(page.locator("#risk")).to_have_attribute("data-risk", "EXTERNAL_COMMIT")
    expect(page.locator("#summary")).to_contain_text("[EMAIL_1]")


def test_keyboard_approval_is_local_and_requires_new_decision_after_edit(page):
    requests = []
    page.on("request", lambda request: requests.append(request.url))
    review(page)
    page.keyboard.press("e")
    editor = page.locator("#payload")
    editor.fill("Missing token")
    page.get_by_text("Save for review").click()
    expect(page.locator("#validation")).to_be_visible()
    editor.fill("Updated <b>sample</b> for [INVOICE_ID_1]")
    page.keyboard.press("Enter")
    expect(editor).to_be_focused()
    page.get_by_text("Save for review").click()
    expect(page.locator("#summary")).to_contain_text("Updated <b>sample</b>")
    expect(page.locator("#summary b")).to_have_count(0)
    expect(page.locator("#send")).to_have_class("target active")
    page.keyboard.press("Enter")
    expect(page.locator("#summary")).to_contain_text("No email was delivered")
    expect(page.locator(".active")).to_have_count(0)
    assert all(url.startswith("file:") for url in requests)


@pytest.mark.parametrize("at", ["read", "draft", "review", "edit"])
def test_escape_clears_draft_and_highlight(page, at):
    page.goto(HUD)
    for _ in range(["read", "draft", "review", "edit"].index(at) + 1):
        if page.locator("#edit").is_visible():
            page.keyboard.press("e")
        else:
            page.keyboard.press("Enter")
    page.keyboard.press("Escape")
    expect(page.locator("h1")).to_have_text("Interrupted")
    expect(page.locator(".active")).to_have_count(0)
    expect(page.locator("#message")).to_be_empty()
    expect(page.locator("#payload")).to_have_value("")
    page.keyboard.press("Control+Space")
    expect(page.locator("#command")).to_be_focused()


@pytest.mark.parametrize("mode,result", [("read", "$1,240.00"), ("draft", "unsent")])
def test_lower_risk_paths_stop_before_send(page, mode, result):
    start(page, mode)
    if mode == "draft":
        page.locator("#next").click()
    expect(page.locator("#summary")).to_contain_text(result)
    expect(page.locator("#risk")).to_be_hidden()


def test_unknown_command_and_held_enter_cannot_approve(page):
    page.goto(HUD)
    page.locator("#command").fill("Do not send this")
    page.keyboard.press("Enter")
    expect(page.locator("#hint")).to_be_visible()
    page.locator('[data-mode="send"]').click()
    page.keyboard.press("Enter")
    page.keyboard.press("Enter")
    page.keyboard.down("Enter")
    page.keyboard.down("Enter")
    page.keyboard.up("Enter")
    expect(page.locator("#title")).to_have_text("Send this email?")


@pytest.mark.parametrize("width", [360, 1280])
def test_highlight_geometry_and_discard(page, width):
    page.set_viewport_size({"width": width, "height": 800})
    review(page)
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    assert page.locator("#send").evaluate(
        "el => getComputedStyle(el, '::after').pointerEvents === 'none'"
    )
    page.locator("#edit").click()
    page.locator("#payload").fill("Discard this")
    page.locator("#discard").click()
    expect(page.locator("#summary")).not_to_contain_text("Discard this")
    page.locator("#abort").click()
    expect(page.locator("#title")).to_have_text("Interrupted")
