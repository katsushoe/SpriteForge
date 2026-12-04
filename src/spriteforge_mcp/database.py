"""SQLite store under <data-root>/db with ordered, forward-only migrations.

Each connection enables WAL, foreign keys and a busy timeout, and transactions stay short so the
HTTP daemon, STDIO mode and CLI diagnostics can share one file. `PRAGMA user_version` records the
applied schema version; a newer file than this build understands is refused rather than altered.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

DATABASE_NAME = "spriteforge.sqlite3"
BUSY_TIMEOUT_MS = 5000

MIGRATIONS: list[str] = [
    # 1: projects
    """
    CREATE TABLE projects (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        description TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX projects_created_at ON projects (created_at);
    """,
    # 2: imported sprite assets (immutable source files under the project folder)
    """
    CREATE TABLE assets (
        id TEXT PRIMARY KEY,
        project_id TEXT NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        name TEXT NOT NULL,
        file_name TEXT NOT NULL,
        format TEXT NOT NULL,
        width INTEGER NOT NULL,
        height INTEGER NOT NULL,
        mode TEXT NOT NULL,
        frame_count INTEGER NOT NULL,
        byte_size INTEGER NOT NULL,
        sha256 TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (project_id, sha256)
    );
    CREATE INDEX assets_project_created ON assets (project_id, created_at);
    """,
    # 3: jobs (`sequence` gives the first-in, first-out order)
    """
    CREATE TABLE jobs (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        id TEXT NOT NULL UNIQUE,
        project_id TEXT NOT NULL REFERENCES projects (id) ON DELETE CASCADE,
        kind TEXT NOT NULL,
        state TEXT NOT NULL CHECK (state IN ('queued', 'running', 'succeeded', 'failed',
            'cancel_requested', 'cancelled', 'interrupted')),
        stage TEXT NOT NULL DEFAULT '',
        completed_units INTEGER NOT NULL DEFAULT 0,
        total_units INTEGER,
        params TEXT NOT NULL,
        result TEXT,
        error TEXT,
        retry_of TEXT REFERENCES jobs (id) ON DELETE SET NULL,
        created_at TEXT NOT NULL,
        started_at TEXT,
        finished_at TEXT,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX jobs_state ON jobs (state, sequence);
    CREATE INDEX jobs_project ON jobs (project_id, sequence);
    CREATE INDEX jobs_retry_of ON jobs (retry_of);
    """,
]
SCHEMA_VERSION = len(MIGRATIONS)


class SchemaTooNew(RuntimeError):
    """The database was written by a newer SpriteForge; this build must not modify it."""


def database_path(root: Path) -> Path:
    return root / "db" / DATABASE_NAME


def open_connection(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=BUSY_TIMEOUT_MS / 1000, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


def schema_version(connection: sqlite3.Connection) -> int:
    return connection.execute("PRAGMA user_version").fetchone()[0]


def migrate(connection: sqlite3.Connection) -> int:
    """Apply pending migrations, each in its own transaction. Returns the resulting version."""
    current = schema_version(connection)
    if current > SCHEMA_VERSION:
        raise SchemaTooNew(f"Database schema {current} is newer than supported {SCHEMA_VERSION}")
    for version in range(current + 1, SCHEMA_VERSION + 1):
        connection.execute("BEGIN IMMEDIATE")
        try:
            # Re-check under the write lock: another process may have migrated meanwhile.
            if schema_version(connection) >= version:
                connection.execute("ROLLBACK")
                continue
            for statement in MIGRATIONS[version - 1].split(";"):
                if statement.strip():
                    connection.execute(statement)
            connection.execute(f"PRAGMA user_version = {version}")
            connection.execute("COMMIT")
        except BaseException:
            connection.execute("ROLLBACK")
            raise
    return schema_version(connection)


@contextmanager
def connect(root: Path) -> Iterator[sqlite3.Connection]:
    connection = open_connection(database_path(root))
    try:
        migrate(connection)
        yield connection
    finally:
        connection.close()


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield connection
    except BaseException:
        connection.execute("ROLLBACK")
        raise
    connection.execute("COMMIT")


def inspect(root: Path) -> dict:
    """Read-only summary for `doctor`; never creates or migrates the file."""
    path = database_path(root)
    if not path.exists():
        return {"state": "not_created", "path": str(path), "supported_schema": SCHEMA_VERSION}
    connection = sqlite3.connect(f"file:{path.as_posix()}?mode=ro", uri=True, timeout=1)
    try:
        version = schema_version(connection)
        integrity = connection.execute("PRAGMA quick_check").fetchone()[0]
    finally:
        connection.close()
    if version > SCHEMA_VERSION:
        state = "newer_than_supported"
    elif version < SCHEMA_VERSION:
        state = "migration_pending"
    else:
        state = "ok" if integrity == "ok" else "integrity_error"
    return {
        "state": state,
        "path": str(path),
        "schema": version,
        "supported_schema": SCHEMA_VERSION,
    }
