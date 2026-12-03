"""Project records (SQLite) and their managed folders under <data-root>/projects/<project-id>.

The database is the source of truth; `project.json` is a convenience copy for people browsing the
folder. Project IDs are generated here (32 lowercase hex characters) and validated on every lookup,
so no caller-supplied text ever becomes part of a filesystem path.
"""

import json
import re
import shutil
import unicodedata
import uuid
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel

from spriteforge_mcp import database
from spriteforge_mcp.config import Paths, atomic_write

PROJECT_ID = re.compile(r"^[0-9a-f]{32}$")
NAME_MAX = 100
DESCRIPTION_MAX = 2000
SUBFOLDERS = ("assets/source", "assets/frames", "assets/exports", "jobs")


class Project(BaseModel):
    id: str
    name: str
    description: str
    created_at: str
    updated_at: str
    path: str


class ProjectList(BaseModel):
    projects: list[Project]


class ProjectNotFound(LookupError):
    pass


def clean_text(value: str, limit: int, field: str, *, required: bool) -> str:
    text = unicodedata.normalize("NFC", value).strip()
    if required and not text:
        raise ValueError(f"{field} must not be empty")
    if len(text) > limit:
        raise ValueError(f"{field} must be at most {limit} characters")
    allowed = "\n\t" if field == "description" else ""
    if any(unicodedata.category(c) == "Cc" and c not in allowed for c in text):
        raise ValueError(f"{field} must not contain control characters")
    return text


def validate_id(project_id: str) -> str:
    if not isinstance(project_id, str) or not PROJECT_ID.fullmatch(project_id):
        raise ValueError("project_id must be 32 lowercase hexadecimal characters")
    return project_id


class ProjectStore:
    def __init__(self, paths: Paths, clock=lambda: datetime.now(UTC)):
        self.paths = paths
        self.clock = clock

    def folder(self, project_id: str) -> Path:
        return self.paths.managed(f"projects/{validate_id(project_id)}")

    def to_model(self, row) -> Project:
        return Project(**dict(row), path=str(self.folder(row["id"])))

    def create(self, name: str, description: str = "") -> Project:
        name = clean_text(name, NAME_MAX, "name", required=True)
        description = clean_text(description, DESCRIPTION_MAX, "description", required=False)
        project_id = uuid.uuid4().hex
        now = self.clock().isoformat(timespec="seconds")
        folder = self.folder(project_id)
        try:
            for sub in SUBFOLDERS:
                (folder / sub).mkdir(parents=True, exist_ok=True)
            with database.connect(self.paths.root) as connection:
                with database.transaction(connection):
                    connection.execute(
                        "INSERT INTO projects (id, name, description, created_at, updated_at)"
                        " VALUES (?, ?, ?, ?, ?)",
                        (project_id, name, description, now, now),
                    )
                row = connection.execute(
                    "SELECT * FROM projects WHERE id = ?", (project_id,)
                ).fetchone()
            project = self.to_model(row)
            metadata = project.model_dump(exclude={"path"})
            atomic_write(
                folder / "project.json",
                json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8"),
            )
        except BaseException:
            # Never leave a folder without a record (or a record pointing at a broken folder).
            self.forget(project_id)
            shutil.rmtree(folder, ignore_errors=True)
            raise
        return project

    def forget(self, project_id: str) -> None:
        try:
            with database.connect(self.paths.root) as connection:
                with database.transaction(connection):
                    connection.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        except Exception:
            pass

    def list(self) -> list[Project]:
        with database.connect(self.paths.root) as connection:
            rows = connection.execute(
                "SELECT * FROM projects ORDER BY created_at, id"
            ).fetchall()
        return [self.to_model(row) for row in rows]

    def get(self, project_id: str) -> Project:
        validate_id(project_id)
        with database.connect(self.paths.root) as connection:
            row = connection.execute(
                "SELECT * FROM projects WHERE id = ?", (project_id,)
            ).fetchone()
        if row is None:
            raise ProjectNotFound(f"Project {project_id} was not found")
        return self.to_model(row)
