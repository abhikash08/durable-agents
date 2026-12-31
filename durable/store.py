import json
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any

from durable.errors import LeaseLost

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    id TEXT PRIMARY KEY,
    input TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    fence INTEGER NOT NULL DEFAULT 0,
    lease_until REAL NOT NULL DEFAULT 0,
    result TEXT,
    error TEXT,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS runs_by_status ON runs (status, created_at);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs (id),
    step INTEGER NOT NULL,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    data TEXT,
    fence INTEGER NOT NULL,
    created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS events_by_run ON events (run_id, id);
"""


@dataclass(frozen=True)
class Lease:
    run_id: str
    input: str
    fence: int


@dataclass(frozen=True)
class Event:
    step: int
    kind: str
    name: str
    fingerprint: str
    data: Any
    fence: int


class Store:
    def __init__(self, path):
        self.path = str(path)
        self.db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode = WAL")
        self.db.execute("PRAGMA synchronous = FULL")
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    @contextmanager
    def _transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    def submit(self, task):
        run_id = uuid.uuid4().hex[:12]
        self.db.execute(
            "INSERT INTO runs (id, input, created_at) VALUES (?, ?, ?)",
            (run_id, task, time.time()),
        )
        return run_id

    def claim(self, lease_seconds, max_claims):
        now = time.time()
        with self._transaction():
            run = self.db.execute(
                """
                SELECT id, input, fence FROM runs
                WHERE status = 'pending' OR (status = 'running' AND lease_until < ?)
                ORDER BY created_at LIMIT 1
                """,
                (now,),
            ).fetchone()
            if run is None:
                return None
            if run["fence"] >= max_claims:
                self.db.execute(
                    "UPDATE runs SET status = 'failed', error = ? WHERE id = ?",
                    (f"gave up after {max_claims} claims", run["id"]),
                )
                return None
            fence = run["fence"] + 1
            self.db.execute(
                "UPDATE runs SET status = 'running', fence = ?, lease_until = ? WHERE id = ?",
                (fence, now + lease_seconds, run["id"]),
            )
            return Lease(run["id"], run["input"], fence)

    def renew(self, lease, lease_seconds):
        self._update_owned(lease, "lease_until = ?", time.time() + lease_seconds)

    def finish(self, lease, status, result=None, error=None):
        self._update_owned(lease, "status = ?, result = ?, error = ?", status, result, error)

    def _update_owned(self, lease, assignments, *values):
        updated = self.db.execute(
            f"UPDATE runs SET {assignments} WHERE id = ? AND fence = ? AND status = 'running'",
            (*values, lease.run_id, lease.fence),
        )
        if updated.rowcount == 0:
            raise LeaseLost(lease.run_id)

    def append(self, lease, step, kind, name, fingerprint, data=None):
        with self._transaction():
            owned = self.db.execute(
                "SELECT 1 FROM runs WHERE id = ? AND fence = ? AND status = 'running'",
                (lease.run_id, lease.fence),
            ).fetchone()
            if owned is None:
                raise LeaseLost(lease.run_id)
            self._insert_event(lease.run_id, step, kind, name, fingerprint, data, lease.fence)

    def resolve(self, run_id, kind, data=None):
        if kind not in ("completed", "retry"):
            raise ValueError(f"cannot resolve a step as {kind!r}")
        with self._transaction():
            run = self.run(run_id)
            if run is None or run["status"] != "review":
                raise ValueError(f"run {run_id} is not waiting for review")
            last = self.events(run_id)[-1]
            self._insert_event(
                run_id, last.step, kind, last.name, last.fingerprint, data, run["fence"]
            )
            self.db.execute(
                "UPDATE runs SET status = 'pending', error = NULL WHERE id = ?", (run_id,)
            )

    def _insert_event(self, run_id, step, kind, name, fingerprint, data, fence):
        self.db.execute(
            """
            INSERT INTO events (run_id, step, kind, name, fingerprint, data, fence, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (run_id, step, kind, name, fingerprint, json.dumps(data), fence, time.time()),
        )

    def run(self, run_id):
        return self.db.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()

    def runs(self):
        return self.db.execute("SELECT * FROM runs ORDER BY created_at").fetchall()

    def events(self, run_id):
        rows = self.db.execute("SELECT * FROM events WHERE run_id = ? ORDER BY id", (run_id,))
        return [
            Event(
                row["step"],
                row["kind"],
                row["name"],
                row["fingerprint"],
                json.loads(row["data"]),
                row["fence"],
            )
            for row in rows
        ]

    def history(self, run_id):
        return {event.step: event for event in self.events(run_id)}
