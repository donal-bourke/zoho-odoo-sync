"""Durable job queue (SQLite) between the webhook receiver and the sync worker.

A job is "sync Zoho <entity> <zoho_id> into Odoo". The webhook only says which
record changed; the worker re-reads it from the Zoho API, so duplicate, replayed
or out-of-order webhooks are harmless: at most one *pending* job exists per
record, and the upsert itself is idempotent on x_zoho_id.

States: pending -> running -> done, or back to pending with exponential backoff,
or dead (dead-letter) after MAX_ATTEMPTS failures or a permanent error.
A webhook that arrives while a job is running adds a new pending job, so a
change made during a sync is never lost.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

MAX_ATTEMPTS = 5
BASE_DELAY = 30.0  # seconds before the first retry; doubles each attempt
MAX_DELAY = 3600.0
DONE_RETENTION = 30 * 86400  # prune finished jobs after 30 days

SCHEMA = """
CREATE TABLE IF NOT EXISTS jobs (
    id          INTEGER PRIMARY KEY,
    entity      TEXT NOT NULL,
    zoho_id     TEXT NOT NULL,
    status      TEXT NOT NULL CHECK (status IN ('pending', 'running', 'done', 'dead')),
    attempts    INTEGER NOT NULL DEFAULT 0,
    next_at     REAL NOT NULL,
    received_at REAL NOT NULL,
    updated_at  REAL NOT NULL,
    last_error  TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS one_pending_per_record ON jobs (entity, zoho_id) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS due ON jobs (status, next_at);
"""


@dataclass(frozen=True)
class Job:
    id: int
    entity: str
    zoho_id: str
    attempts: int


def backoff(attempts: int) -> float:
    """Delay before retry number ``attempts`` (1-based): 30s, 60s, 120s, 240s, ..."""
    return min(BASE_DELAY * 2 ** (attempts - 1), MAX_DELAY)


class JobQueue:
    def __init__(self, path: str | Path, *, clock: Callable[[], float] = time.time) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(SCHEMA)
        self._lock = threading.Lock()
        self._clock = clock

    def close(self) -> None:
        self._db.close()

    def enqueue(self, entity: str, zoho_id: str) -> None:
        """Queue a sync; a no-op if one is already pending for this record."""
        now = self._clock()
        with self._lock:
            self._db.execute(
                "INSERT INTO jobs (entity, zoho_id, status, next_at, received_at, updated_at)"
                " VALUES (?, ?, 'pending', ?, ?, ?)"
                " ON CONFLICT (entity, zoho_id) WHERE status = 'pending' DO NOTHING",
                (entity, zoho_id, now, now, now),
            )

    def claim(self) -> Job | None:
        """Take the oldest due pending job and mark it running."""
        now = self._clock()
        with self._lock:
            row = self._db.execute(
                "SELECT id, entity, zoho_id, attempts FROM jobs"
                " WHERE status = 'pending' AND next_at <= ? ORDER BY next_at, id LIMIT 1",
                (now,),
            ).fetchone()
            if row is None:
                return None
            self._db.execute("UPDATE jobs SET status = 'running', updated_at = ? WHERE id = ?", (now, row[0]))
            return Job(*row)

    def done(self, job: Job) -> None:
        self._finish(job, "done", None)

    def failed(self, job: Job, error: str, *, permanent: bool = False) -> str:
        """Record a failure; retry with backoff, or dead-letter. Returns the new status."""
        attempts = job.attempts + 1
        if permanent or attempts >= MAX_ATTEMPTS:
            self._finish(job, "dead", error, attempts)
            return "dead"
        now = self._clock()
        with self._lock:
            # A newer webhook may already have queued this record again; then this retry is redundant.
            dup = self._db.execute(
                "SELECT 1 FROM jobs WHERE entity = ? AND zoho_id = ? AND status = 'pending'", (job.entity, job.zoho_id)
            ).fetchone()
            if dup:
                self._db.execute(
                    "UPDATE jobs SET status = 'done', attempts = ?, updated_at = ?, last_error = ? WHERE id = ?",
                    (attempts, now, f"superseded by a newer webhook; last error: {error}", job.id),
                )
                return "superseded"
            self._db.execute(
                "UPDATE jobs SET status = 'pending', attempts = ?, next_at = ?, updated_at = ?, last_error = ?"
                " WHERE id = ?",
                (attempts, now + backoff(attempts), now, error, job.id),
            )
        return "pending"

    def _finish(self, job: Job, status: str, error: str | None, attempts: int | None = None) -> None:
        with self._lock:
            self._db.execute(
                "UPDATE jobs SET status = ?, attempts = ?, updated_at = ?, last_error = ? WHERE id = ?",
                (status, job.attempts if attempts is None else attempts, self._clock(), error, job.id),
            )

    def recover(self) -> int:
        """At start-up: jobs left 'running' by a crash go back to pending; old done jobs are pruned."""
        now = self._clock()
        with self._lock:
            # Re-queue unless a pending job for the same record already exists (unique index).
            stuck = self._db.execute("SELECT id, entity, zoho_id FROM jobs WHERE status = 'running'").fetchall()
            for jid, entity, zoho_id in stuck:
                exists = self._db.execute(
                    "SELECT 1 FROM jobs WHERE entity = ? AND zoho_id = ? AND status = 'pending'", (entity, zoho_id)
                ).fetchone()
                status = "done" if exists else "pending"
                self._db.execute(
                    "UPDATE jobs SET status = ?, next_at = ?, updated_at = ? WHERE id = ?", (status, now, now, jid)
                )
            self._db.execute("DELETE FROM jobs WHERE status = 'done' AND updated_at < ?", (now - DONE_RETENTION,))
            return len(stuck)

    def counts(self) -> dict[str, int]:
        with self._lock:
            rows = self._db.execute("SELECT status, COUNT(*) FROM jobs GROUP BY status").fetchall()
        return {s: 0 for s in ("pending", "running", "done", "dead")} | dict(rows)

    def dead(self, limit: int = 50) -> list[tuple[int, str, str, int, str]]:
        """Dead-letter jobs, newest first: (id, entity, zoho_id, attempts, last_error)."""
        with self._lock:
            return self._db.execute(
                "SELECT id, entity, zoho_id, attempts, last_error FROM jobs WHERE status = 'dead'"
                " ORDER BY updated_at DESC LIMIT ?",
                (limit,),
            ).fetchall()

    def retry_dead(self) -> int:
        """Re-queue every dead-letter job (e.g. after fixing the data in Zoho)."""
        n = 0
        for _, entity, zoho_id, _, _ in self.dead(limit=-1):
            self.enqueue(entity, zoho_id)
            n += 1
        with self._lock:
            self._db.execute("UPDATE jobs SET status = 'done', updated_at = ? WHERE status = 'dead'", (self._clock(),))
        return n
