"""End-to-end coverage using disposable local audit and schedule databases."""

import csv
import json
import sqlite3
from datetime import datetime, timedelta

from openpyxl import load_workbook
from playwright.sync_api import expect

from taskdive.agents.personal import PersonalStore
from taskdive.memory.store import AuditRunRecord, TaskDiveMemoryStore
from taskdive.schedules import Recurrence, Schedule
from tests.test_studio import serve_studio
from web.activity import activity
from web.app import create_studio_app


def test_migrate_and_link_desktop_occurrences(tmp_path):
    path = tmp_path / "personal.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute(
            "CREATE TABLE schedule (id INTEGER PRIMARY KEY, due REAL, task TEXT, launch INTEGER)"
        )
        db.execute("INSERT INTO schedule VALUES (1, 100, 'Legacy', 1)")
    desktop = PersonalStore(path)
    audit = TaskDiveMemoryStore(tmp_path / "taskdive.sqlite3")
    assert activity(audit, None)[0]["name"] == "Legacy"
    assert desktop.claim(desktop.jobs()[0], 401)
    now = datetime.now().replace(microsecond=0)
    desktop.schedule(now, "Reminder", False)
    assert desktop.claim(desktop.jobs()[0], now.timestamp())
    removed = desktop.schedule(
        now, "Cancelled", True, recurrence=Recurrence(start=now, repeat="weekly")
    )
    desktop.remove(removed)
    desktop.schedule(
        now, "Open Calculator", True, recurrence=Recurrence(start=now, repeat="daily")
    )
    assert desktop.claim(desktop.jobs()[0], now.timestamp(), run_id="linked")
    audit.record_run(
        AuditRunRecord(run_id="linked", command="Desktop task", status="COMPLETED")
    )
    data = activity(audit, None)
    assert len(data) == 5
    assert {item["status"] for item in data} == {
        "DELIVERED",
        "MISSED",
        "CANCELLED",
        "COMPLETED",
        "UPCOMING",
    }
    run = next(row for row in data if row.get("run"))
    assert run["name"] == "Open Calculator"
    future = next(item for item in data if item["status"] == "UPCOMING")
    assert run["repeat"] == "Daily" and run["next"] == future["next"]
    assert (
        next(row for row in data if row["status"] == "CANCELLED")["repeat"] == "Weekly"
    )
    audit.close()


def export(page, scope, fmt, tmp_path):
    page.locator("#download").click()
    page.get_by_label("Include", exact=True).select_option(scope)
    page.get_by_label("File format").select_option(fmt)
    with page.expect_download(timeout=6000) as result:
        page.get_by_text("Download file", exact=True).click()
    out = tmp_path / result.value.suggested_filename
    result.value.save_as(out)
    assert out.suffix == "." + fmt
    return out


def test_activity_controls(page, tmp_path):
    audit = TaskDiveMemoryStore(tmp_path / "taskdive.sqlite3")
    desktop = PersonalStore(tmp_path / "personal.sqlite3")
    now = datetime.now().replace(second=0, microsecond=0)
    later = now + timedelta(days=2)
    desktop.schedule(later, "Team meeting", False)
    desktop.schedule(
        later,
        "Open Calculator",
        True,
        recurrence=Recurrence(start=later, repeat="weekly"),
    )
    desktop.remove(desktop.schedule(later, "Cancelled job", True))
    audit.add_schedule(
        Schedule(start=later, command="Daily draft", repeat="daily"), later
    )
    for index in range(12):
        audit.record_run(
            AuditRunRecord(
                run_id=str(index),
                command=f"=1+{index}",
                status="COMPLETED",
                metadata={"source": "spotlight"},
            )
        )
    queues = (desktop.jobs(), audit.schedules())
    with serve_studio(create_studio_app(memory_store=audit)) as root:
        page.emulate_media(reduced_motion="reduce")
        page.goto(root)
        expect(page.locator("#recent span")).to_have_text("16")
        assert page.locator(".views span").all_text_contents() == [
            "16",
            "12",
            "4",
            "2",
            "0",
        ]
        page.locator("#new").click()
        page.locator("#command").fill("Saved item")
        page.locator("#save-info summary").click()
        page.locator("#save").click()
        expect(page.locator("#saved span")).to_have_text("1")
        page.locator("#scheduled").click()
        page.locator("#from").fill(later.date().isoformat())
        page.locator("#to").fill(later.date().isoformat())
        expect(page.locator(".row")).to_have_count(3)
        page.locator("#status").select_option("upcoming")
        page.locator("#query").fill("calculator")
        expect(page.locator(".row")).to_have_count(1)
        exported = json.loads(
            export(page, "filtered", "json", tmp_path).read_text(encoding="utf8")
        )
        assert (
            len(exported) == 1
            and exported[0]["Frequency"] == "Weekly"
            and exported[0]["Next"]
        )
        page.locator("#recurring").click()
        expect(page.locator(".row")).to_have_count(2)
        book = load_workbook(export(page, "all", "xlsx", tmp_path))
        assert book.active.max_row == 17
        assert book.active["A17"].data_type == "s"
        page.locator("#now").click()
        with export(page, "tab", "csv", tmp_path).open(
            encoding="utf-8-sig", newline=""
        ) as stream:
            rows = list(csv.DictReader(stream))
            assert len(rows) == 12 and rows[0]["Description"].startswith("'=")
        page.locator("#clear").click()
        page.get_by_text("Cancel", exact=True).click()
        expect(page.locator("#now span")).to_have_text("12")
        page.locator("#clear").click()
        page.get_by_text("Confirm clear").click()
        expect(page.locator("#now span")).to_have_text("0")
        expect(page.locator("#scheduled span")).to_have_text("4")
        page.locator("#recent").click()
        page.locator("#clear").click()
        page.get_by_label("Include", exact=True).select_option("all")
        page.get_by_text("Confirm clear").click()
        expect(page.locator("#recent span")).to_have_text("3")
        page.reload()
        expect(page.locator("#saved span")).to_have_text("1")
        expect(page.locator("#scheduled span")).to_have_text("3")
        assert page.request.post(root + "/api/activity/clear", data=[]).status == 403
        assert page.request.get(root + "/api/workflows").json()["tasks"] == []
        assert (desktop.jobs(), audit.schedules()) == queues
        for width in (320, 390, 480, 768, 900, 1440):
            page.set_viewport_size({"width": width, "height": 800})
            assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    audit.close()
    reopened = TaskDiveMemoryStore(tmp_path / "taskdive.sqlite3")
    assert len(activity(reopened, None)) == 3
    assert len(reopened.list_runs()) == 12
    reopened.close()
