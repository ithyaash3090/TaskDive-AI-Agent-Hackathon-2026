"""Read the local queues and join scheduled occurrences to their audit runs."""

import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from io import BytesIO

from taskdive.schedules import REVIEW


def stamp(seconds):
    return datetime.fromtimestamp(seconds, UTC).isoformat()


def frequency(rule):
    if not rule or rule["repeat"] == "once":
        return ""
    if rule["repeat"] == "custom":
        days = rule["days"]
        return "Daily" if days == 1 else f"Every {days} days"
    return rule["repeat"].capitalize()


def desktop_activity(path):
    """The website must never take a write lock on Spotlight's live queue."""
    if not path.exists():
        return [], []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        db.row_factory = sqlite3.Row
        # Spotlight owns migrations. Accept installations still on the old schema.
        tables = {
            row[0]
            for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        }
        queue = (
            [dict(row) for row in db.execute("SELECT * FROM schedule")]
            if "schedule" in tables
            else []
        )
        events = (
            db.execute("SELECT * FROM occurrences").fetchall()
            if "occurrences" in tables
            else []
        )
        return queue, events


def activity(store, active):
    runs = {run.run_id: run.model_dump() for run in store.list_runs(limit=None)}
    if active:
        runs[active["run_id"]] = active
    pending = {}
    dates = {}
    events = []
    if str(store.db_path) != ":memory:":
        queue, history = desktop_activity(store.db_path.with_name("personal.sqlite3"))
        for row in queue:
            key = row["id"]
            pending["desktop", key] = (
                row["due"],
                row["task"],
                row["launch"],
                row.get("recurrence"),
            )
            dates["desktop", key] = row.get("created")
        events.extend(("desktop", row) for row in history)
    queue, history = store.schedule_activity()
    for key, raw, due, created in queue:
        dates["web", key] = created
        pending["web", key] = (
            datetime.fromisoformat(due).timestamp(),
            json.loads(raw)["command"],
            True,
            raw,
        )
    events.extend(("web", row) for row in history)

    def schedule_fields(source, key, name, launch, raw, due):
        rule = json.loads(raw) if raw else None
        upcoming = pending.get((source, key))
        if upcoming and upcoming[1:] != (name, launch, raw):
            upcoming = None
        if rule and rule.get("end") and rule["end"] < datetime.now().date().isoformat():
            upcoming = None
        return dict(
            name=name,
            source=source,
            scheduled=stamp(due),
            kind="Draft" if source == "web" or launch == REVIEW else "Task" if launch else "Reminder",
            category="recurring" if frequency(rule) else "scheduled",
            repeat=frequency(rule),
            end=rule.get("end") if rule else None,
            next=stamp(upcoming[0]) if upcoming else None,
        )

    items = []
    for (source, key), (due, name, launch, raw) in pending.items():
        fields = schedule_fields(source, key, name, launch, raw, due)
        expired = fields["end"] and fields["end"] < datetime.now().date().isoformat()
        if expired:
            fields["next"] = None
        items.append(
            dict(
                id=f"queue:{source}:{key}",
                created=stamp(dates.get((source, key)) or due),
                status="EXPIRED" if expired else "UPCOMING",
                queue=key,
                **fields,
            )
        )
    for source, row in events:
        ident, key, due, name, launch, raw, status, occurred, run_id = row
        run = runs.pop(run_id, None)
        fields = schedule_fields(source, key, name, launch, raw, due)
        if status == "REPLACED":
            fields["next"] = None
        items.append(
            dict(
                id=run_id if run else "event:" + ident,
                created=run["created_at_utc"] if run else stamp(occurred),
                status=run["status"] if run else status,
                run=run_id if run else None,
                live=bool(run and run is active),
                **fields,
            )
        )
    for key, run in runs.items():
        spotlight = (
            run is active or run.get("metadata", {}).get("source") == "spotlight"
        )
        items.append(
            dict(
                id=key,
                run=key,
                name=run["command"],
                status=run["status"],
                created=run["created_at_utc"],
                live=run is active,
                category="now" if spotlight else "other",
                kind="Do Now" if spotlight else "Workflow",
            )
        )
    hidden = store.hidden_activity()
    return sorted(
        (item for item in items if item["id"] not in hidden),
        key=lambda item: datetime.fromisoformat(item["created"]).timestamp(),
        reverse=True,
    )


def spreadsheet(rows):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    book = Workbook()
    sheet = book.active
    sheet.title = "TaskDive activity"
    sheet.freeze_panes = "B2"
    for index, width in enumerate([52, 30, 30, 19, 25, 20, 30, 30], 1):
        sheet.column_dimensions[get_column_letter(index)].width = width
    for i, row in enumerate(rows, 1):
        for j, text in enumerate(row, 1):
            cell = sheet.cell(i, j, text)
            cell.data_type = "s"  # Never interpret a task as a formula.
            if i == 1:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="25272C")
    sheet.auto_filter.ref = sheet.dimensions
    output = BytesIO()
    book.save(output)
    return output.getvalue()
