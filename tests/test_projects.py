import asyncio
import json
import sqlite3
from contextlib import closing
from datetime import UTC, datetime

import pytest

from spriteforge_mcp import database
from spriteforge_mcp.cli import main
from spriteforge_mcp.config import Paths
from spriteforge_mcp.projects import ProjectNotFound, ProjectStore
from spriteforge_mcp.server import build_mcp_server


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path / "data")


@pytest.fixture
def store(paths):
    return ProjectStore(paths, clock=lambda: datetime(2026, 12, 4, 9, 0, tzinfo=UTC))


def test_migration_creates_schema_with_wal_and_is_repeatable(paths):
    with database.connect(paths.root) as connection:
        assert database.schema_version(connection) == database.SCHEMA_VERSION
        assert connection.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert connection.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    with database.connect(paths.root) as connection:
        assert database.migrate(connection) == database.SCHEMA_VERSION


def test_newer_schema_is_refused_without_changes(paths):
    path = database.database_path(paths.root)
    path.parent.mkdir(parents=True)
    with closing(sqlite3.connect(path)) as raw:
        raw.execute(f"PRAGMA user_version = {database.SCHEMA_VERSION + 1}")
    with pytest.raises(database.SchemaTooNew):
        with database.connect(paths.root):
            pass
    with closing(sqlite3.connect(path)) as raw:
        assert raw.execute("PRAGMA user_version").fetchone()[0] == database.SCHEMA_VERSION + 1
        assert raw.execute("SELECT count(*) FROM sqlite_master").fetchone()[0] == 0


def test_create_list_get_round_trip(store, paths):
    created = store.create("  Hero walk  ", "Side view\n8 frames")
    assert created.name == "Hero walk"
    assert created.description == "Side view\n8 frames"
    assert created.created_at == "2026-12-04T09:00:00+00:00"
    folder = paths.root / "projects" / created.id
    assert created.path == str(folder)
    for sub in ("assets/source", "assets/frames", "assets/exports", "jobs"):
        assert (folder / sub).is_dir()
    metadata = json.loads((folder / "project.json").read_text(encoding="utf-8"))
    assert metadata["id"] == created.id and "path" not in metadata
    second = store.create("Slime")
    assert [p.id for p in store.list()] == sorted([created.id, second.id], key=lambda i: (
        "2026-12-04T09:00:00+00:00", i))
    assert store.get(created.id) == created


@pytest.mark.parametrize(
    "name, message",
    [("", "empty"), ("   ", "empty"), ("x" * 101, "at most"), ("bad\x00name", "control"),
     ("two\nlines", "control")],
)
def test_invalid_names_are_rejected_without_side_effects(store, paths, name, message):
    with pytest.raises(ValueError, match=message):
        store.create(name)
    assert not (paths.root / "projects").exists() or not any((paths.root / "projects").iterdir())


@pytest.mark.parametrize(
    "project_id", ["..", "../secrets", "ABCDEF" * 6, "0" * 31, "0" * 33, "g" * 32, ""]
)
def test_project_ids_are_validated_before_any_path_use(store, project_id):
    with pytest.raises(ValueError, match="project_id"):
        store.get(project_id)


def test_unknown_project_is_reported(store):
    with pytest.raises(ProjectNotFound):
        store.get("0" * 32)


def test_failed_metadata_write_rolls_back_folder_and_record(store, paths, monkeypatch):
    from spriteforge_mcp import projects

    def fail(path, data):
        raise OSError("Simulated disk write error")

    monkeypatch.setattr(projects, "atomic_write", fail)
    with pytest.raises(OSError):
        store.create("Broken")
    assert store.list() == []
    assert not any((paths.root / "projects").iterdir())


def test_doctor_database_state_does_not_create_the_file(paths, capsys, monkeypatch):
    from spriteforge_mcp import cli

    assert cli.database_state(paths)["state"] == "not_created"
    assert not database.database_path(paths.root).exists()
    ProjectStore(paths).create("Any")
    state = cli.database_state(paths)
    assert state["state"] == "ok" and state["schema"] == database.SCHEMA_VERSION


def test_mcp_tools_share_the_store(paths):
    async def exercise():
        server = build_mcp_server(paths=paths)
        names = [tool.name for tool in await server.list_tools()]
        assert names[:4] == ["get_version", "create_project", "list_projects", "get_project"]
        _, created = await server.call_tool("create_project", {"name": "Knight"})
        _, listed = await server.call_tool("list_projects", {})
        assert [p["id"] for p in listed["projects"]] == [created["id"]]
        _, fetched = await server.call_tool("get_project", {"project_id": created["id"]})
        assert fetched["name"] == "Knight"

    asyncio.run(exercise())


def test_cli_doctor_reports_missing_database(paths, capsys):
    assert main(["--data-root", str(paths.root), "doctor"]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["database"]["state"] == "not_created"
