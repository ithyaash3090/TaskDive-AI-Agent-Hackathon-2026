"""Local Spotlight tools and one-time desktop tasks."""

from __future__ import annotations

import os
import re
import sqlite3
import stat
import time
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from taskdive.agents.app_launcher import (
    _default_user_folder,
    _FILE_CATEGORY_EXTS,
    _USER_FILE_EXTS,
    catalog_app_aliases,
    is_safe_app_launch_target,
)
from taskdive.agents.desktop_language import POLITE, DesktopError, RejectedCommand
from taskdive.agents.desktop_plan import APPS, Action
from taskdive.agents.in_app import desktop_steps
from taskdive.agents.shortcuts import ShortcutRequest
from taskdive.agents.whatsapp import WhatsAppMessage, scheduled_whatsapp
from taskdive.enclave import PIIEnclave
from taskdive.memory import occurrences
from taskdive.schedules import REVIEW, Recurrence


_DAY = r"(?:today|tomorrow|(?:on )?\d{4}-\d{2}-\d{2})"
_CLOCK = r"\d{1,2}(?::\d{2}(?::\d{2})?)?(?: ?[ap]m)?"
_DURATION = r"\d{1,5} (?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)"
_WHEN = rf"(?:in {_DURATION}|{_DAY} (?:at )?{_CLOCK}|at {_CLOCK}(?: {_DAY})?)"
_TIME_HELP = "Try ‘Remind me to submit my assignment at 6 PM’ or ‘Schedule open Calculator in 10 minutes’."


def schedule_when(value: str) -> str:
    """Normalize a standalone When field to the same grammar as a spoken command."""
    text = " ".join(value.lower().split())
    if re.fullmatch(_DURATION, text):
        text = "in " + text
    if re.fullmatch(_CLOCK, text):
        text = "at " + text
    if not re.fullmatch(_WHEN, text):
        raise RejectedCommand("Enter a time, a duration or YYYY-MM-DD at HH:MM.")
    return text


def schedule_time(value: str, now: datetime) -> datetime:
    text = schedule_when(value)
    if text.startswith("in "):
        _, amount, unit = text.split()
        if int(amount) < 1:
            raise RejectedCommand("Choose a time in the future.")
        seconds = {"s": 1, "m": 60, "h": 3600, "d": 86400}[unit[0]]
        return datetime.fromtimestamp(now.timestamp() + int(amount) * seconds)
    day = re.search(_DAY, text)
    clock = re.sub(rf"{_DAY}|at|\s", "", text)
    meridiem = clock.endswith(("am", "pm"))
    fmt = (
        ("%I" if meridiem else "%H")
        + ("", ":%M", ":%M:%S")[clock.count(":")]
        + ("%p" if meridiem else "")
    )
    try:
        date = now.date()
        if day and day[0] not in {"today", "tomorrow"}:
            date = datetime.strptime(day[0].removeprefix("on "), "%Y-%m-%d").date()
        due = datetime.combine(date, datetime.strptime(clock, fmt).time())
        if "tomorrow" in text or (due <= now and not day):
            due += timedelta(days=1)
        valid = due > now and datetime.fromtimestamp(due.timestamp()) == due
    except (ValueError, OSError, OverflowError) as exc:
        raise RejectedCommand("Choose a valid date and time.") from exc
    if not valid:
        raise RejectedCommand("Choose a valid future time.")
    return due


def split_schedule(body):
    """Accept the time before or after the task, including in the dropdown."""
    match = re.fullmatch(rf"(?P<time>{_WHEN})[, ]+(?P<task>.+)", body, re.I)
    if not match:
        match = re.fullmatch(rf"(?P<task>.+?) +(?P<time>{_WHEN})[.!?]?", body, re.I)
    return (match["task"].strip(), match["time"]) if match else None


def parse_schedule(text, now, lookup=None, *, allow_review=False):
    prefix = re.match(r"^(remind me|set (?:a )?reminder|schedule)\b[:, ]*", text, re.I)
    if not prefix:
        return None
    body = text[prefix.end() :]
    if re.fullmatch(_WHEN, body, re.I):
        raise RejectedCommand(_TIME_HELP)
    parts = split_schedule(body)
    if not parts:
        raise RejectedCommand(_TIME_HELP)
    task, when = parts
    task = re.sub(r"^(?:to|for) ", "", task, flags=re.I).strip()
    if not task:
        raise RejectedCommand(_TIME_HELP)
    launch = prefix[1].lower() == "schedule"
    if launch:
        task, launch = schedule_task(task, lookup, allow_review=allow_review)
    return schedule_time(when, now), task, launch


def command_text(command):
    text = POLITE.sub("", command.strip())
    return text if re.match(r"^schedule\b", text, re.I) else text.rstrip(".!?")


def local_action(text):
    """Recognize local operations without changing the store during validation."""
    lower = text.casefold()
    if re.fullmatch(
        r"(?:show|list|view) (?:my )?(?:reminders|scheduled tasks|schedule)", lower
    ):
        return "upcoming", ()
    if re.fullmatch(r"(?:show|list|view) (?:my )?(?:custom )?shortcuts", lower):
        return "shortcuts", ()
    if m := re.fullmatch(
        r"(?:(?:create|add|save|define) (?:a )?shortcut (?:called )?|when i say )"
        r"(.+?)(?:\s*[:,=]\s*| (?:to|for|as) | (?=open ))(.+)",
        text,
        re.I,
    ):
        return "define", (m[1].strip('"“”'), m[2])
    if m := re.fullmatch(
        r"(?:cancel|delete|remove) (?:reminder|scheduled task|task) #?(\d{1,9})", lower
    ):
        return "cancel", (int(m[1]),)
    if m := re.fullmatch(r"(?:delete|remove|forget) shortcut (.+)", lower):
        return "delete", (m[1],)
    if re.fullmatch(
        r"undo (?:that|what you just did|(?:my |the )?(?:last|previous) (?:task|action|command|step))",
        lower,
    ):
        return "undo", ()
    return None, ()


def validate_shortcut(name, task):
    name = name.strip().casefold()
    if not re.fullmatch(r"[\w][\w -]{0,47}", name) or re.match(
        r"^(?:undo|cancel|delete|schedule|remind|show|list|find|search|open|run|send|type|write|create|when|stop|activate|remove)\b",
        name,
    ):
        raise RejectedCommand("Choose a short name like ‘study mode’.")
    app_steps(task)
    return name


def shortcut_task(text, lookup):
    name = re.sub(r"^(?:run shortcut|activate|run) ", "", text.casefold())
    return lookup(name) if lookup else None


def app_or_file(text):
    """Use the same exact app lists and local file grammar in both modes."""
    if re.match(r"^(?:open|launch|start) ", text, re.I):
        try:
            return app_steps(text)
        except RejectedCommand:
            pass
    return file_query(text, datetime.now())


class NeedsForeground(RejectedCommand):
    pass


def schedule_task(task, lookup=None, *, allow_review=True, review=False):
    if (
        not task.strip()
        or not task.isprintable()
        or len(task.encode("utf-16-le")) > 1600
    ):
        raise RejectedCommand("Use a shorter, single-line task.")
    if review:
        return task, REVIEW
    text = command_text(task)
    action, args = local_action(text)
    if action == "define":
        validate_shortcut(*args)
        return task, True
    if action in {"upcoming", "shortcuts"}:
        return task, True
    if allow_review and (
        action or re.match(r"^(schedule|remind me|set (?:a )?reminder)\b", text, re.I)
    ):
        # Undo, deletion and nested schedules depend on state at the time of use.
        return task, REVIEW
    if app_or_file(text):
        return task, True
    task = shortcut_task(text, lookup) or task
    try:
        ScheduledCommand(task).validate()
    except NeedsForeground:
        if not allow_review:
            raise
        return task, REVIEW
    return task, True


@dataclass(frozen=True, repr=False)
class ScheduledCommand:
    text: str

    def plan(self, enclave):
        if prepared := app_or_file(command_text(self.text)):
            return prepared
        command = scheduled_whatsapp(self.text)
        steps = desktop_steps(command, enclave)
        first = steps[0]
        if isinstance(first, WhatsAppMessage) and not re.search(
            r"\b(?:whats\s?app?|wapp|wp|wa)\b", self.text, re.I
        ):
            raise RejectedCommand(
                "Name WhatsApp explicitly or choose ‘Review in Do Now when due’."
            )
        if (
            isinstance(first, ShortcutRequest) and not first.app and not first.is_global
        ) or (
            isinstance(first, Action)
            and first.action not in {"open", "switch", "close", "calculate"}
        ):
            raise NeedsForeground("Name the target app for a scheduled action.")
        return steps

    def validate(self):
        if not self.text.isprintable() or len(self.text) > 800:
            raise RejectedCommand("Use a shorter, single-line task.")
        enclave = PIIEnclave()
        try:
            self.plan(enclave)
        except NeedsForeground:
            raise
        except DesktopError as exc:
            self._check_foreground(enclave, exc)
            raise RejectedCommand(str(exc)) from exc
        finally:
            # Literal typing tokens belong to one execution, never to the database.
            enclave.vault.clear()

    def _check_foreground(self, enclave, error):
        # A parser-only probe for requests like "click Settings" which require
        # focus to parse. Its output must never reach the execution worker.
        target = object()
        try:
            probe = desktop_steps(self.text, enclave, foreground=target)
        except DesktopError:
            return
        for step in probe:
            for control in getattr(step, "controls", (step,)):
                if getattr(control, "hwnd", None) is target or getattr(
                    control, "use_foreground", False
                ):
                    raise NeedsForeground(
                        "Name the target app for a scheduled action."
                    ) from error


def app_steps(command: str) -> list[Action]:
    """Compile the whole list before opening anything. Never replay free-form actions."""
    aliases = {
        name.casefold(): key
        for catalog in (catalog_app_aliases(), APPS)
        for key, names in catalog.items()
        for name in (key, *names)
    }
    # Web aliases can also name a native app. Prefer the exact app requested.
    aliases.update({"whatsapp": "whatsapp", "spotify": "spotify"})
    if not re.match(r"^(?:open|launch|start) ", command, re.I):
        raise RejectedCommand("Use ‘open’ followed by up to eight app names.")
    parts = re.split(
        r"\s*[,;]\s*(?:and )?|\s+(?:and then|then|and|&)\s+", command.casefold()
    )
    if len(parts) > 8:
        raise RejectedCommand("Choose up to eight apps.")
    steps = []
    for part in parts:
        app = aliases.get(re.sub(r"^(?:open|launch|start) ", "", part.strip()))
        if not app or not is_safe_app_launch_target(app):
            raise RejectedCommand(
                "Only known app names are supported. Try ‘open Chrome and Notepad’."
            )
        steps.append(Action(action="open", value=app))
    return steps


@dataclass(frozen=True)
class Created:
    table: str
    key: int


class PersonalStore:
    """Small local database shared across tray restarts and runtime upgrades."""

    def __init__(self, path):
        self.path = path
        self._initialized = False

    def query(self, sql, args=(), *, event=None):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
                if not self._initialized:
                    db.execute("BEGIN IMMEDIATE")
                    db.execute(
                        "CREATE TABLE IF NOT EXISTS shortcuts (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE, task TEXT)"
                    )
                    db.execute(
                        "CREATE TABLE IF NOT EXISTS schedule (id INTEGER PRIMARY KEY AUTOINCREMENT, due REAL, task TEXT, launch INTEGER, recurrence TEXT)"
                    )
                    if "recurrence" not in {
                        r[1] for r in db.execute("PRAGMA table_info(schedule)")
                    }:
                        db.execute("ALTER TABLE schedule ADD COLUMN recurrence TEXT")
                    if "created" not in {
                        r[1] for r in db.execute("PRAGMA table_info(schedule)")
                    }:
                        db.execute("ALTER TABLE schedule ADD COLUMN created REAL")
                    occurrences.migrate(db)
                    db.commit()
                    self._initialized = True
                cursor = db.execute(sql, args)
                if event and cursor.rowcount:
                    occurrences.record(db, *event)
                if cursor.description:
                    return cursor.fetchall()
                return cursor.lastrowid if sql.startswith("INSERT") else cursor.rowcount
        except sqlite3.IntegrityError as exc:
            raise RejectedCommand(
                "That shortcut exists. Delete it first or use a different name."
            ) from exc
        except (sqlite3.Error, OSError) as exc:
            raise RejectedCommand(
                "Couldn’t access local shortcuts and reminders."
            ) from exc

    def shortcuts(self):
        return self.query("SELECT id,name,task FROM shortcuts ORDER BY name")

    def lookup(self, name):
        if self.path.exists():
            rows = self.query(
                "SELECT task FROM shortcuts WHERE name=?", (name.casefold(),)
            )
            if rows:
                return rows[0][0]
        return None

    def define(self, name, task):
        name = validate_shortcut(name, task)
        return Created(
            "shortcuts",
            self.query("INSERT INTO shortcuts(name,task) VALUES (?,?)", (name, task)),
        )

    def schedule(self, due, task, launch, *, replace_id=None, recurrence=None):
        values = (
            due.timestamp(),
            task,
            launch,
            recurrence.model_dump_json() if recurrence else None,
            time.time(),
        )
        if replace_id is not None:
            previous = next((job for job in self.jobs() if job[0] == replace_id), None)
            if not previous or not self.query(
                "UPDATE schedule SET due=?,task=?,launch=?,recurrence=?,created=? "
                "WHERE id=? AND due=? AND task=? AND launch=? AND recurrence IS ?",
                (*values, *previous),
                event=(previous, "REPLACED"),
            ):
                raise RejectedCommand("This item is no longer pending.")
            return None
        return Created(
            "schedule",
            self.query(
                "INSERT INTO schedule(due,task,launch,recurrence,created) VALUES (?,?,?,?,?)",
                values,
            ),
        )

    def pending(self):
        return [row[:4] for row in self.jobs()]

    def jobs(self):
        if not self.path.exists():
            return []
        return self.query(
            "SELECT id,due,task,launch,recurrence FROM schedule ORDER BY due,id"
        )

    def claim(self, job, now, *, run_id=None):
        """Advance before dispatch so a restart or a second worker can't replay a send."""
        _, due, _, _, raw = job
        if due > now:
            return False
        status = (
            "DELIVERED"
            if not job[3]
            else "MISSED"
            if now - due >= 300
            else "PRESENTED"
            if job[3] == REVIEW
            else "DISPATCHED"
        )
        event = (job, status, run_id)
        where = " WHERE id=? AND due=? AND task=? AND launch=? AND recurrence IS ?"
        if raw:
            try:
                rule = Recurrence.model_validate_json(raw)
                earliest = datetime.fromtimestamp(now) + timedelta(microseconds=1)
                following = rule.next_at(earliest)
                if following:
                    return bool(
                        self.query(
                            "UPDATE schedule SET due=?" + where,
                            (following.timestamp(), *job),
                            event=event,
                        )
                    )
            except (ValueError, OverflowError, OSError) as exc:
                raise RejectedCommand("Check the repeat interval in Upcoming.") from exc
        return bool(self.query("DELETE FROM schedule" + where, job, event=event))

    def remove(self, entry):
        if entry.table not in {"schedule", "shortcuts"}:
            raise ValueError("Invalid entry")
        if entry.table == "schedule":
            job = next((row for row in self.jobs() if row[0] == entry.key), None)
            if job and self.query(
                "DELETE FROM schedule WHERE id=? AND due=? AND task=? AND launch=? AND recurrence IS ?",
                job,
                event=(job, "CANCELLED"),
            ):
                return
            raise RejectedCommand("That item is no longer pending.")
        if not self.query("DELETE FROM shortcuts WHERE id=?", (entry.key,)):
            raise RejectedCommand("That item is no longer pending.")


_TYPES = {**_FILE_CATEGORY_EXTS, "note": frozenset({".txt", ".md"})}
_EXTENSIONS = (_USER_FILE_EXTS | frozenset().union(*_TYPES.values())) - {".url", ".lnk"}
_ROOTS = ("documents", "downloads", "desktop")
_TYPE_WORDS = {alias: key for key in _TYPES for alias in (key, key + "s")}


@dataclass(frozen=True)
class FileQuery:
    roots: tuple[str, ...]
    extensions: frozenset[str]
    terms: tuple[str, ...]
    start: float
    end: float


def file_query(text: str, now: datetime) -> FileQuery | None:
    match = re.fullmatch(r"(?:find|locate|search(?: for)?) (.+)", text.casefold())
    if not match:
        return None
    body = match[1]
    folder = re.search(
        r"\b(?:in|under|from|on) (?:my |the )?(documents|downloads|desktop)(?: folder)?\b",
        body,
    )
    if folder:
        body = body[: folder.start()] + " " + body[folder.end() :]
    date = re.search(
        r"\b(today|yesterday|this week|last week|last \d{1,3} days?)\b", body
    )
    start, end = 0, float("inf")
    if date:
        body = body[: date.start()] + " " + body[date.end() :]
        day = datetime.combine(now.date(), datetime.min.time())
        first, last = day, day + timedelta(days=1)
        if date[0] == "yesterday":
            first, last = day - timedelta(days=1), day
        elif "week" in date[0]:
            first = day - timedelta(days=day.weekday())
            if date[0] == "last week":
                first, last = first - timedelta(days=7), first
        elif date[0].startswith("last "):
            first = now - timedelta(days=int(date[0].split()[1]))
        start, end = first.timestamp(), last.timestamp()
    tokens = re.findall(r"[\w]+", body)
    kinds = [t for t in tokens if t in _TYPE_WORDS]
    if not (folder or kinds or re.search(r"\.[a-z0-9]{2,5}$", body.strip())):
        return None
    kind = next((_TYPE_WORDS[t] for t in kinds if _TYPE_WORDS[t] != "file"), "file")
    skip = set(kinds) | {
        "the",
        "my",
        "a",
        "an",
        "i",
        "that",
        "edited",
        "changed",
        "modified",
        "saved",
        "created",
        "downloaded",
        "from",
        "on",
        "named",
        "called",
        "containing",
        "most",
        "recent",
        "latest",
        "last",
    }
    return FileQuery(
        (folder[1],) if folder else _ROOTS,
        _TYPES[kind] or _EXTENSIONS,
        tuple(t for t in tokens if t not in skip),
        start,
        end,
    )


def _searchable_directory(path):
    try:
        info = path.lstat()
        # Python 3.11 has no isjunction(). Exclude directory links and mount points.
        return stat.S_ISDIR(info.st_mode) and (
            os.name != "nt" or info.st_reparse_tag != stat.IO_REPARSE_TAG_MOUNT_POINT
        )
    except OSError:
        return False


def find_files(query, stop, folders=_default_user_folder):
    """Read metadata only, bounded by depth and entry count. Never follow junctions."""
    matches = {}
    scanned = 0
    for kind in query.roots:
        for root in folders(kind):
            if not _searchable_directory(root):
                continue
            for directory, children, names in os.walk(root, followlinks=False):
                if stop.is_set():
                    return [], False
                here = Path(directory)
                children[:] = (
                    [
                        name
                        for name in children
                        if not name.startswith(".")
                        and name not in {"node_modules", "__pycache__"}
                        and _searchable_directory(here / name)
                    ]
                    if len(here.relative_to(root).parts) < 6
                    else []
                )
                for name in names:
                    if stop.is_set():
                        return [], False
                    scanned += 1
                    if scanned > 50000:
                        return sorted(matches.items(), key=lambda item: -item[1])[
                            :50
                        ], True
                    path = here / name
                    if (
                        name.startswith((".", "~$"))
                        or path.suffix.lower() not in query.extensions
                    ):
                        continue
                    if not all(term in name.casefold() for term in query.terms):
                        continue
                    try:
                        if not path.is_symlink() and path.is_file():
                            stamp = path.stat().st_mtime
                            if query.start <= stamp < query.end:
                                matches[path] = stamp
                    except OSError:
                        continue
    return sorted(matches.items(), key=lambda item: -item[1])[:50], len(matches) > 50
