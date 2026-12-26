"""Browser fixtures for the Phase 1 local prototypes."""

import os
import shutil
import sys

import pytest


@pytest.fixture(scope="session")
def browser():
    from playwright.sync_api import sync_playwright

    # Use the browser shipped with Windows or the GitHub Ubuntu runner when present.
    with sync_playwright() as engine:
        executable = os.environ.get("TASKDIVE_CHROMIUM") or shutil.which(
            "google-chrome"
        )
        options = {}
        if executable:
            options["executable_path"] = executable
        elif sys.platform == "win32":
            options["channel"] = "msedge"
        instance = engine.chromium.launch(**options)
        yield instance
        instance.close()


@pytest.fixture
def page(browser):
    context = browser.new_context()
    tab = context.new_page()
    errors = []
    tab.on("pageerror", lambda error: errors.append(str(error)))
    tab.set_default_timeout(4000)
    yield tab
    context.close()
    assert not errors
