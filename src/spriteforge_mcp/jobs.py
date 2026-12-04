"""Persistent jobs: SQLite state machine plus the daemon's worker threads.

    queued -> running -> succeeded | failed | interrupted
    queued -> cancelled
    running -> cancel_requested -> cancelled

The database is the queue, so STDIO mode can list, cancel and retry jobs while only the HTTP daemon
executes them. Cancellation is cooperative: handlers call `JobContext.progress` or `check`, which
raise when the job was cancelled or the daemon is stopping.
"""

import json
import logging
import re
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import closing
from datetime import UTC, datetime
from typing import Any, Literal, get_args

from pydantic import BaseModel

from spriteforge_mcp import database
from spriteforge_mcp.projects import ProjectStore, validate_id

JobState = Literal[
    "queued", "running", "succeeded", "failed", "cancel_requested", "cancelled", "interrupted"
]
JOB_ID = re.compile(r"^[0-9a-f]{32}$")
KIND = re.compile(r"^[a-z][a-z0-9_]{0,63}$")
MAX_QUEUED = 100
MAX_PARAMS_BYTES = 64 * 1024
MAX_LIST = 200
MAX_TEXT = 500
POLL_SECONDS = 1.0
ACTIVE = "('running', 'cancel_requested')"
UNFINISHED = "('queued', 'running', 'cancel_requested')"

logger = logging.getLogger(__name__)


class Job(BaseModel):
    id: str
    project_id: str
    kind: str
    state: JobState
    stage: str
    completed_units: int
    total_units: int | None
    percent: int | None
    params: dict[str, Any]
    result: dict[str, Any] | None
    error: str | None
    retry_of: str | None
    created_at: str
    started_at: str | None
    finished_at: str | None
    updated_at: str


class JobList(BaseModel):
    jobs: list[Job]


class JobNotFound(LookupError):
    pass


class JobError(Exception):
    """Raised by handlers; the message is stored and shown to clients, so keep it non-secret."""


class JobStopped(Exception):
    """The running handler must return: the job was cancelled or the daemon is stopping."""


def validate_job_id(job_id: str) -> str:
    if not isinstance(job_id, str) or not JOB_ID.fullmatch(job_id):
        raise ValueError("job_id must be 32 lowercase hexadecimal characters")
    return job_id


def to_model(row) -> Job:
    values = dict(row)
    values.pop("sequence")
    values["params"] = json.loads(values["params"])
    values["result"] = json.loads(values["result"]) if values["result"] is not None else None
    total = values["total_units"]
    percent = min(100, values["completed_units"] * 100 // total) if total else None
    return Job(**values, percent=100 if values["state"] == "succeeded" else percent)


class JobStore:
    def __init__(self, projects: ProjectStore, clock=lambda: datetime.now(UTC)):
        self.projects = projects
        self.clock = clock

    def now(self) -> str:
        return self.clock().isoformat(timespec="seconds")

    def connect(self):
        return database.connect(self.projects.paths.root)

    def insert(self, connection, project_id, kind, params, retry_of=None) -> Job:
        """Queue a job; the caller holds the write transaction, so the limit cannot be raced."""
        queued = connection.execute(
            "SELECT count(*) FROM jobs WHERE state = 'queued'"
        ).fetchone()[0]
        if queued >= MAX_QUEUED:
            raise ValueError(f"the job queue is full ({MAX_QUEUED} queued jobs)")
        now = self.now()
        row = connection.execute(
            "INSERT INTO jobs (id, project_id, kind, state, params, retry_of, created_at,"
            " updated_at) VALUES (?, ?, ?, 'queued', ?, ?, ?, ?) RETURNING *",
            (uuid.uuid4().hex, project_id, kind, params, retry_of, now, now),
        ).fetchone()
        return to_model(row)

    def submit(self, project_id: str, kind: str, params: dict[str, Any]) -> Job:
        if not KIND.fullmatch(kind):
            raise ValueError("kind must be a snake_case name")
        encoded = json.dumps(params, ensure_ascii=False, allow_nan=False)
        if len(encoded.encode("utf-8")) > MAX_PARAMS_BYTES:
            raise ValueError(f"job parameters must be at most {MAX_PARAMS_BYTES} bytes")
        self.projects.get(project_id)
        with self.connect() as connection, database.transaction(connection):
            return self.insert(connection, project_id, kind, encoded)

    @staticmethod
    def fetch(connection, job_id: str):
        row = connection.execute("SELECT * FROM jobs WHERE id = ?", (job_id,)).fetchone()
        if row is None:
            raise JobNotFound(f"Job {job_id} was not found")
        return row

    def get(self, job_id: str) -> Job:
        validate_job_id(job_id)
        with self.connect() as connection:
            return to_model(self.fetch(connection, job_id))

    def list(
        self, project_id: str | None = None, state: str | None = None, limit: int = 50
    ) -> list[Job]:
        if not 1 <= limit <= MAX_LIST:
            raise ValueError(f"limit must be 1..{MAX_LIST}")
        if state is not None and state not in get_args(JobState):
            raise ValueError("unknown job state")
        if project_id is not None:
            self.projects.get(validate_id(project_id))
        with self.connect() as connection:
            rows = connection.execute(
                "SELECT * FROM jobs WHERE (?1 IS NULL OR project_id = ?1)"
                " AND (?2 IS NULL OR state = ?2) ORDER BY sequence DESC LIMIT ?3",
                (project_id, state, limit),
            ).fetchall()
        return [to_model(row) for row in rows]

    def cancel(self, job_id: str) -> Job:
        """Queued jobs stop at once; running jobs stop at their next check. Otherwise a no-op."""
        validate_job_id(job_id)
        now = self.now()
        with self.connect() as connection, database.transaction(connection):
            state = self.fetch(connection, job_id)["state"]
            if state == "queued":
                connection.execute(
                    "UPDATE jobs SET state = 'cancelled', finished_at = ?1, updated_at = ?1"
                    " WHERE id = ?2",
                    (now, job_id),
                )
            elif state == "running":
                connection.execute(
                    "UPDATE jobs SET state = 'cancel_requested', updated_at = ? WHERE id = ?",
                    (now, job_id),
                )
            return to_model(self.fetch(connection, job_id))

    def retry(self, job_id: str) -> Job:
        """Queue a new job with the same parameters; an unfinished retry is returned instead."""
        validate_job_id(job_id)
        with self.connect() as connection, database.transaction(connection):
            row = self.fetch(connection, job_id)
            if row["state"] not in ("failed", "cancelled", "interrupted"):
                raise ValueError("only failed, cancelled or interrupted jobs can be retried")
            pending = connection.execute(
                f"SELECT * FROM jobs WHERE retry_of = ? AND state IN {UNFINISHED}", (job_id,)
            ).fetchone()
            if pending is not None:
                return to_model(pending)
            return self.insert(connection, row["project_id"], row["kind"], row["params"], job_id)

    def counts(self) -> dict[str, int]:
        with self.connect() as connection:
            row = connection.execute(
                f"SELECT count(*) FILTER (WHERE state IN {ACTIVE}) AS active,"
                " count(*) FILTER (WHERE state = 'queued') AS queued FROM jobs"
            ).fetchone()
        return {"active_jobs": row["active"], "queued_jobs": row["queued"]}

    # --- used by the daemon's workers only ----------------------------------------------

    def claim(self) -> Job | None:
        now = self.now()
        with self.connect() as connection, database.transaction(connection):
            row = connection.execute(
                "UPDATE jobs SET state = 'running', started_at = ?1, updated_at = ?1"
                " WHERE sequence = (SELECT min(sequence) FROM jobs WHERE state = 'queued')"
                " RETURNING *",
                (now,),
            ).fetchone()
        return to_model(row) if row is not None else None

    def progress(self, job_id: str, stage: str, completed: int, total: int | None) -> None:
        with self.connect() as connection, database.transaction(connection):
            connection.execute(
                "UPDATE jobs SET stage = ?, completed_units = ?, total_units = ?, updated_at = ?"
                f" WHERE id = ? AND state IN {ACTIVE}",
                (stage[:MAX_TEXT], completed, total, self.now(), job_id),
            )

    def finish(self, job_id: str, state: str, result: dict | None = None, error: str | None = None):
        """Record the outcome once. A requested cancellation always ends as cancelled."""
        encoded = json.dumps(result, ensure_ascii=False) if result is not None else None
        with self.connect() as connection, database.transaction(connection):
            current = connection.execute(
                f"SELECT state FROM jobs WHERE id = ? AND state IN {ACTIVE}", (job_id,)
            ).fetchone()
            if current is None:
                return
            if current["state"] == "cancel_requested":
                state, encoded, error = "cancelled", None, None
            connection.execute(
                "UPDATE jobs SET state = ?1, result = ?2, error = ?3, finished_at = ?4,"
                " updated_at = ?4 WHERE id = ?5",
                (state, encoded, error[:MAX_TEXT] if error else None, self.now(), job_id),
            )

    def interrupt_active(self) -> int:
        """Close jobs no worker is running any more (after a restart or an unclean stop)."""
        with self.connect() as connection, database.transaction(connection):
            return connection.execute(
                "UPDATE jobs SET state = CASE state WHEN 'running' THEN 'interrupted'"
                " ELSE 'cancelled' END, finished_at = ?1, updated_at = ?1"
                f" WHERE state IN {ACTIVE}",
                (self.now(),),
            ).rowcount


class JobContext:
    """What a handler sees of its job."""

    def __init__(self, store: JobStore, job: Job, stopping: threading.Event):
        self.store = store
        self.job = job
        self.stopping = stopping

    def check(self) -> None:
        if self.stopping.is_set() or self.store.get(self.job.id).state != "running":
            raise JobStopped

    def progress(self, stage: str, completed: int = 0, total: int | None = None) -> None:
        self.store.progress(self.job.id, stage, completed, total)
        self.check()


Handler = Callable[[JobContext], dict[str, Any] | None]


class JobRunner:
    """Worker threads owned by the HTTP daemon."""

    def __init__(
        self,
        store: JobStore,
        handlers: dict[str, Handler],
        workers: int = 1,
        poll_seconds: float = POLL_SECONDS,
    ):
        self.store = store
        self.handlers = handlers
        self.workers = workers
        self.poll_seconds = poll_seconds
        self.stopping = threading.Event()
        self.threads: list[threading.Thread] = []

    def start(self) -> None:
        """A database problem disables jobs but must not keep the daemon from starting."""
        try:
            interrupted = self.store.interrupt_active()
        except Exception:
            logger.exception("Job manager is unavailable")
            return
        if interrupted:
            logger.warning("Closed %d job(s) left over from the previous run", interrupted)
        for index in range(self.workers):
            thread = threading.Thread(target=self.work, name=f"job-worker-{index}", daemon=True)
            self.threads.append(thread)
            thread.start()

    def status(self) -> dict:
        try:
            if any(thread.is_alive() for thread in self.threads):
                return {**self.store.counts(), "jobs_available": True}
        except Exception as error:
            logger.warning("Job counts are unavailable: %s", type(error).__name__)
        return {"active_jobs": 0, "queued_jobs": 0, "jobs_available": False}

    def stop(self, timeout: float) -> None:
        self.stopping.set()
        deadline = time.monotonic() + timeout
        for thread in self.threads:
            thread.join(max(0, deadline - time.monotonic()))
        if any(thread.is_alive() for thread in self.threads):
            # The handler ignored the request; its late result is discarded by `finish`.
            self.store.interrupt_active()

    def work(self) -> None:
        path = database.database_path(self.store.projects.paths.root)
        # Staying connected avoids recreating SQLite's WAL files on every poll.
        with closing(database.open_connection(path)) as connection:
            while not self.stopping.is_set():
                try:
                    waiting = connection.execute(
                        "SELECT 1 FROM jobs WHERE state = 'queued' LIMIT 1"
                    ).fetchone()
                    job = self.store.claim() if waiting else None
                    if job is not None:
                        self.run(job)
                        continue
                except Exception:
                    logger.exception("Job worker error")
                self.stopping.wait(self.poll_seconds)

    def run(self, job: Job) -> None:
        handler = self.handlers.get(job.kind)
        if handler is None:
            self.store.finish(job.id, "failed", error=f"Unsupported job kind: {job.kind}")
            return
        try:
            result = handler(JobContext(self.store, job, self.stopping))
            self.store.finish(job.id, "succeeded", result=result)
        except JobStopped:
            self.store.finish(job.id, "interrupted")
        except JobError as error:
            self.store.finish(job.id, "failed", error=str(error))
        except Exception as error:
            # Arbitrary exception text may hold paths or credentials: log it, do not store it.
            logger.exception("Job %s failed", job.id)
            self.store.finish(
                job.id, "failed", error=f"Internal error ({type(error).__name__}); see the log"
            )
