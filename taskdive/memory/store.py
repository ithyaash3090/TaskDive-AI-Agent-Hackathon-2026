"""SQLite Audit Ledger and Episodic Visual Recovery Store."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from taskdive.memory import occurrences
from taskdive.schedules import Schedule
from taskdive.schemas import BlockerClass


class AuditRunRecord(BaseModel):
    """Top-level execution run stored in the SQLite audit ledger."""

    run_id: str
    command: str
    window_title: str = ""
    status: str = "RUNNING"
    cloud_egress_kb: float = 0.0
    created_at_utc: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    metadata: dict[str, Any] = Field(default_factory=dict)


class AuditStepRecord(BaseModel):
    """Individual step telemetry record stored in the SQLite audit ledger."""

    run_id: str
    step_id: str
    intent: str
    action_type: str
    risk_tier: str = ""
    ground_source: str = ""
    roi_ssim: float | None = None
    passed: bool = True
    latency_ms: float = 0.0
    created_at_utc: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())
    detail: dict[str, Any] = Field(default_factory=dict)


class EpisodicRecoveryRecord(BaseModel):
    """Cached blocker recovery plan keyed by (app_signature, blocker_class)."""

    app_signature: str
    blocker_class: BlockerClass
    recovery_plan: list[dict[str, Any]]
    hit_count: int = 0
    success_count: int = 0
    updated_at_utc: str = Field(default_factory=lambda: datetime.now(UTC).isoformat())


class TaskDiveMemoryStore:
    """Thread-safe SQLite store for audit telemetry and episodic recovery memory."""

    def __init__(
        self, db_path: Path | str = Path(".taskdive/taskdive.sqlite3")
    ) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            str(self.db_path),
            check_same_thread=False,
        )
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def add_schedule(self, schedule: Schedule, due: datetime):
        with self._lock, self._conn:
            self._conn.execute(
                "INSERT INTO schedules (spec, due, created) VALUES (?, ?, ?)",
                (
                    schedule.model_dump_json(),
                    due.isoformat(),
                    datetime.now().timestamp(),
                ),
            )

    def schedules(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM schedules ORDER BY due, id"
            ).fetchall()
        return [
            (
                row["id"],
                Schedule.model_validate_json(row["spec"]),
                datetime.fromisoformat(row["due"]),
            )
            for row in rows
        ]

    def schedule_activity(self):
        """Read queue and occurrence rows at the same point in time."""
        with self._lock, self._conn:
            self._conn.execute("BEGIN")
            queue = self._conn.execute(
                "SELECT id,spec,due,created FROM schedules"
            ).fetchall()
            events = self._conn.execute("SELECT * FROM occurrences").fetchall()
            return queue, events

    def hidden_activity(self):
        with self._lock:
            return {r[0] for r in self._conn.execute("SELECT id FROM cleared_activity")}

    def clear_activity(self, ids):
        # This connection only writes visibility markers, never queue or audit rows.
        with self._lock, self._conn:
            self._conn.executemany(
                "INSERT OR IGNORE INTO cleared_activity VALUES (?)",
                [(key,) for key in ids],
            )

    def link_draft(self, key, run_id):
        with self._lock, self._conn:
            self._conn.execute(
                "UPDATE occurrences SET run_id=? WHERE id=?", (run_id, key)
            )

    def remove_schedule(self, key: int, status="CANCELLED"):
        with self._lock, self._conn:
            row = self._conn.execute(
                "DELETE FROM schedules WHERE id=? RETURNING spec,due", (key,)
            ).fetchone()
            if row:
                spec = Schedule.model_validate_json(row[0])
                occurrences.record(
                    self._conn,
                    (
                        key,
                        datetime.fromisoformat(row[1]).timestamp(),
                        spec.command,
                        1,
                        row[0],
                    ),
                    status,
                )

    def claim_draft(self, now: datetime, *, with_id=False):
        # Compare the previous due time so two clients cannot claim the same draft.
        for key, spec, due in self.schedules():
            if due > now:
                break
            if spec.end and now.date() > spec.end:
                self.remove_schedule(key, "EXPIRED")
                continue
            following = spec.next_at(now + timedelta(microseconds=1))
            with self._lock, self._conn:
                if following:
                    result = self._conn.execute(
                        "UPDATE schedules SET due=? WHERE id=? AND due=?",
                        (following.isoformat(), key, due.isoformat()),
                    )
                else:
                    result = self._conn.execute(
                        "DELETE FROM schedules WHERE id=? AND due=?",
                        (key, due.isoformat()),
                    )
                if result.rowcount:
                    event = occurrences.record(
                        self._conn,
                        (key, due.timestamp(), spec.command, 1, spec.model_dump_json()),
                        "PRESENTED",
                    )
                    return (event, spec.command) if with_id else spec.command

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("BEGIN IMMEDIATE")
            occurrences.migrate(self._conn)
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS cleared_activity (id TEXT PRIMARY KEY)"
            )
            self._conn.execute(
                "CREATE TABLE IF NOT EXISTS schedules (id INTEGER PRIMARY KEY AUTOINCREMENT, spec TEXT NOT NULL, due TEXT NOT NULL)"
            )
            if "created" not in {
                r[1] for r in self._conn.execute("PRAGMA table_info(schedules)")
            }:
                self._conn.execute("ALTER TABLE schedules ADD COLUMN created REAL")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS runs (
                    run_id TEXT PRIMARY KEY,
                    command TEXT NOT NULL,
                    window_title TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'RUNNING',
                    cloud_egress_kb REAL NOT NULL DEFAULT 0.0,
                    created_at_utc TEXT NOT NULL,
                    metadata_json TEXT NOT NULL DEFAULT '{}'
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS step_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id TEXT NOT NULL,
                    step_id TEXT NOT NULL,
                    intent TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    risk_tier TEXT NOT NULL DEFAULT '',
                    ground_source TEXT NOT NULL DEFAULT '',
                    roi_ssim REAL,
                    passed INTEGER NOT NULL DEFAULT 1,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    created_at_utc TEXT NOT NULL,
                    detail_json TEXT NOT NULL DEFAULT '{}',
                    FOREIGN KEY(run_id) REFERENCES runs(run_id)
                )
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS episodic_recovery (
                    app_signature TEXT NOT NULL,
                    blocker_class TEXT NOT NULL,
                    recovery_plan_json TEXT NOT NULL,
                    hit_count INTEGER NOT NULL DEFAULT 0,
                    success_count INTEGER NOT NULL DEFAULT 0,
                    updated_at_utc TEXT NOT NULL,
                    PRIMARY KEY (app_signature, blocker_class)
                )
                """
            )
            self._conn.commit()

    def record_run(self, run: AuditRunRecord, *, only_if_new: bool = False) -> None:
        """Insert or update an execution run in the audit ledger."""
        conflict = (
            "DO NOTHING"
            if only_if_new
            else """
            DO UPDATE SET
                status = excluded.status,
                cloud_egress_kb = excluded.cloud_egress_kb,
                metadata_json = excluded.metadata_json
        """
        )
        with self._lock:
            self._conn.execute(
                f"""
                INSERT INTO runs (
                    run_id, command, window_title, status,
                    cloud_egress_kb, created_at_utc, metadata_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(run_id) {conflict}
                """,
                (
                    run.run_id,
                    run.command,
                    run.window_title,
                    run.status,
                    run.cloud_egress_kb,
                    run.created_at_utc,
                    json.dumps(run.metadata),
                ),
            )
            self._conn.commit()

    def record_step(self, step: AuditStepRecord) -> None:
        """Append a step execution/verification record to the audit ledger."""
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO step_events (
                    run_id, step_id, intent, action_type, risk_tier,
                    ground_source, roi_ssim, passed, latency_ms,
                    created_at_utc, detail_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    step.run_id,
                    step.step_id,
                    step.intent,
                    step.action_type,
                    step.risk_tier,
                    step.ground_source,
                    step.roi_ssim,
                    1 if step.passed else 0,
                    step.latency_ms,
                    step.created_at_utc,
                    json.dumps(step.detail),
                ),
            )
            self._conn.commit()

    def list_runs(self, limit: int | None = 50) -> list[AuditRunRecord]:
        """Return recent audit runs ordered newest-first."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM runs ORDER BY created_at_utc DESC LIMIT ?",
                (-1 if limit is None else max(1, limit),),
            ).fetchall()
        return [
            AuditRunRecord(
                run_id=row["run_id"],
                command=row["command"],
                window_title=row["window_title"],
                status=row["status"],
                cloud_egress_kb=float(row["cloud_egress_kb"]),
                created_at_utc=row["created_at_utc"],
                metadata=json.loads(row["metadata_json"]),
            )
            for row in rows
        ]

    def get_run_detail(
        self,
        run_id: str,
    ) -> tuple[AuditRunRecord | None, list[AuditStepRecord]]:
        """Fetch a single run and its ordered step records."""
        with self._lock:
            run_row = self._conn.execute(
                "SELECT * FROM runs WHERE run_id = ?",
                (run_id,),
            ).fetchone()
            if run_row is None:
                return None, []
            step_rows = self._conn.execute(
                "SELECT * FROM step_events WHERE run_id = ? ORDER BY id ASC",
                (run_id,),
            ).fetchall()

        run = AuditRunRecord(
            run_id=run_row["run_id"],
            command=run_row["command"],
            window_title=run_row["window_title"],
            status=run_row["status"],
            cloud_egress_kb=float(run_row["cloud_egress_kb"]),
            created_at_utc=run_row["created_at_utc"],
            metadata=json.loads(run_row["metadata_json"]),
        )
        steps = [
            AuditStepRecord(
                run_id=row["run_id"],
                step_id=row["step_id"],
                intent=row["intent"],
                action_type=row["action_type"],
                risk_tier=row["risk_tier"],
                ground_source=row["ground_source"],
                roi_ssim=row["roi_ssim"],
                passed=bool(row["passed"]),
                latency_ms=float(row["latency_ms"]),
                created_at_utc=row["created_at_utc"],
                detail=json.loads(row["detail_json"]),
            )
            for row in step_rows
        ]
        return run, steps

    def cache_recovery_plan(
        self,
        app_signature: str,
        blocker_class: BlockerClass,
        recovery_plan: list[dict[str, Any]],
    ) -> EpisodicRecoveryRecord:
        """Persist or update a verified recovery plan for (app_signature, blocker_class)."""
        now = datetime.now(UTC).isoformat()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO episodic_recovery (
                    app_signature, blocker_class, recovery_plan_json,
                    hit_count, success_count, updated_at_utc
                ) VALUES (?, ?, ?, 0, 1, ?)
                ON CONFLICT(app_signature, blocker_class) DO UPDATE SET
                    recovery_plan_json = excluded.recovery_plan_json,
                    success_count = episodic_recovery.success_count + 1,
                    updated_at_utc = excluded.updated_at_utc
                """,
                (
                    app_signature,
                    blocker_class.value,
                    json.dumps(recovery_plan),
                    now,
                ),
            )
            self._conn.commit()
        rec = self.lookup_recovery_plan(
            app_signature, blocker_class, increment_hit=False
        )
        assert rec is not None
        return rec

    def lookup_recovery_plan(
        self,
        app_signature: str,
        blocker_class: BlockerClass,
        *,
        increment_hit: bool = True,
    ) -> EpisodicRecoveryRecord | None:
        """Look up a cached episodic recovery plan for (app_signature, blocker_class)."""
        with self._lock:
            if increment_hit:
                self._conn.execute(
                    """
                    UPDATE episodic_recovery
                    SET hit_count = hit_count + 1
                    WHERE app_signature = ? AND blocker_class = ?
                    """,
                    (app_signature, blocker_class.value),
                )
                self._conn.commit()
            row = self._conn.execute(
                """
                SELECT * FROM episodic_recovery
                WHERE app_signature = ? AND blocker_class = ?
                """,
                (app_signature, blocker_class.value),
            ).fetchone()

        if row is None:
            return None
        return EpisodicRecoveryRecord(
            app_signature=row["app_signature"],
            blocker_class=BlockerClass(row["blocker_class"]),
            recovery_plan=json.loads(row["recovery_plan_json"]),
            hit_count=int(row["hit_count"]),
            success_count=int(row["success_count"]),
            updated_at_utc=row["updated_at_utc"],
        )

    def list_recovery_plans(self) -> list[EpisodicRecoveryRecord]:
        """Return all cached episodic recovery plans."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM episodic_recovery ORDER BY updated_at_utc DESC"
            ).fetchall()
        return [
            EpisodicRecoveryRecord(
                app_signature=row["app_signature"],
                blocker_class=BlockerClass(row["blocker_class"]),
                recovery_plan=json.loads(row["recovery_plan_json"]),
                hit_count=int(row["hit_count"]),
                success_count=int(row["success_count"]),
                updated_at_utc=row["updated_at_utc"],
            )
            for row in rows
        ]

    def telemetry_summary(self) -> dict[str, Any]:
        """Compute aggregate run, step, latency, and zero-egress telemetry."""
        with self._lock:
            run_row = self._conn.execute(
                """
                SELECT COUNT(*) AS total_runs,
                       COALESCE(SUM(cloud_egress_kb), 0.0) AS total_egress_kb
                FROM runs
                """
            ).fetchone()
            step_row = self._conn.execute(
                """
                SELECT COUNT(*) AS total_steps,
                       COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms,
                       SUM(CASE WHEN ground_source = 'UIA_FAST_PATH' THEN 1 ELSE 0 END) AS tier1_steps,
                       SUM(CASE WHEN ground_source = 'VLM_ROI_CROP' THEN 1 ELSE 0 END) AS tier2_steps
                FROM step_events
                """
            ).fetchone()
            rec_row = self._conn.execute(
                """
                SELECT COUNT(*) AS cached_plans,
                       COALESCE(SUM(hit_count), 0) AS recovery_hits
                FROM episodic_recovery
                """
            ).fetchone()

        return {
            "total_runs": int(run_row["total_runs"]),
            "total_egress_kb": float(run_row["total_egress_kb"]),
            "total_steps": int(step_row["total_steps"]),
            "avg_latency_ms": round(float(step_row["avg_latency_ms"]), 3),
            "tier1_steps": int(step_row["tier1_steps"] or 0),
            "tier2_steps": int(step_row["tier2_steps"] or 0),
            "cached_recovery_plans": int(rec_row["cached_plans"]),
            "recovery_hits": int(rec_row["recovery_hits"]),
        }

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            self._conn.close()
