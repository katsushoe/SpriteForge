import asyncio
import base64
import io
from datetime import UTC, datetime

import pytest
from PIL import Image

from spriteforge_mcp import assets as assets_module
from spriteforge_mcp import database
from spriteforge_mcp.assets import AssetNotFound, AssetStore
from spriteforge_mcp.config import Paths
from spriteforge_mcp.projects import ProjectNotFound, ProjectStore
from spriteforge_mcp.server import build_mcp_server

RED = (255, 0, 0, 255)
BLUE = (0, 0, 255, 255)


def sprite_bytes(fmt="PNG", size=(16, 16), mode="RGBA") -> bytes:
    """A 16x16 test sprite: transparent, a 4x6 red body at (5,4) and a 2x2 blue mark at (7,6)."""
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    for x in range(5, 9):
        for y in range(4, 10):
            image.putpixel((x, y), RED)
    for x in range(7, 9):
        for y in range(6, 8):
            image.putpixel((x, y), BLUE)
    image.putpixel((0, 0), (10, 20, 30, 128))
    if mode != "RGBA":
        image = image.convert(mode)
    buffer = io.BytesIO()
    image.save(buffer, fmt)
    return buffer.getvalue()


def animated_gif(frames=3) -> bytes:
    images = [Image.new("RGB", (8, 8), (40 * index, 0, 0)) for index in range(frames)]
    buffer = io.BytesIO()
    images[0].save(buffer, "GIF", save_all=True, append_images=images[1:], duration=100)
    return buffer.getvalue()


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path / "data")


@pytest.fixture
def projects(paths):
    return ProjectStore(paths, clock=lambda: datetime(2026, 12, 4, 9, 0, tzinfo=UTC))


@pytest.fixture
def store(projects):
    return AssetStore(projects, clock=lambda: datetime(2026, 12, 4, 10, 0, tzinfo=UTC))


@pytest.fixture
def project(projects):
    return projects.create("Hero")


def write(tmp_path, name, data):
    path = tmp_path / name
    path.write_bytes(data)
    return str(path)


def test_load_from_path_keeps_bytes_and_records_metadata(store, project, tmp_path, paths):
    data = sprite_bytes()
    asset = store.load(project.id, path=write(tmp_path, "hero idle.png", data))
    assert asset.name == "hero idle.png"
    assert (asset.format, asset.width, asset.height, asset.mode) == ("PNG", 16, 16, "RGBA")
    assert asset.frame_count == 1 and asset.byte_size == len(data)
    assert asset.created_at == "2026-12-04T10:00:00+00:00"
    stored = paths.root / "projects" / project.id / "assets" / "source" / f"{asset.id}.png"
    assert asset.path == str(stored)
    assert stored.read_bytes() == data
    assert store.list(project.id) == [asset]
    assert store.get(project.id, asset.id) == asset


def test_load_from_base64_uses_given_or_default_name(store, project):
    encoded = base64.b64encode(sprite_bytes("WEBP")).decode("ascii")
    asset = store.load(project.id, data_base64=encoded)
    assert asset.name == "sprite.webp" and asset.format == "WEBP"
    named = store.load(project.id, data_base64=base64.b64encode(sprite_bytes("BMP")).decode(),
                       name="  walk sheet ")
    assert named.name == "walk sheet" and named.path.endswith(".bmp")


def test_identical_bytes_return_the_existing_asset(store, project, tmp_path, paths):
    data = sprite_bytes()
    first = store.load(project.id, path=write(tmp_path, "a.png", data))
    again = store.load(project.id, data_base64=base64.b64encode(data).decode(), name="other")
    assert again == first
    assert len(list((paths.root / "projects" / project.id / "assets" / "source").iterdir())) == 1


def test_animated_gif_counts_and_decodes_every_frame(store, project):
    asset = store.load(project.id, data_base64=base64.b64encode(animated_gif(4)).decode())
    assert (asset.format, asset.frame_count, asset.mode) == ("GIF", 4, "P")


@pytest.mark.parametrize(
    "kwargs, message",
    [
        ({}, "exactly one"),
        ({"path": "C:\\x.png", "data_base64": "AAAA"}, "exactly one"),
        ({"data_base64": "not base64!"}, "Base64"),
        ({"data_base64": ""}, "empty"),
        ({"data_base64": base64.b64encode(b"plain text").decode()}, "decodable"),
        ({"data_base64": base64.b64encode(sprite_bytes("JPEG", mode="RGB")).decode()},
         "unsupported"),
        ({"data_base64": base64.b64encode(sprite_bytes()[:60]).decode()}, "decodable"),
    ],
)
def test_invalid_input_is_rejected_without_side_effects(store, project, paths, kwargs, message):
    with pytest.raises(ValueError, match=message):
        store.load(project.id, **kwargs)
    assert store.list(project.id) == []
    assert not any((paths.root / "projects" / project.id / "assets" / "source").iterdir())


@pytest.mark.parametrize(
    "path",
    ["relative.png", "\\\\server\\share\\a.png", "//server/share/a.png", "\\\\?\\C:\\a.png",
     "\\\\.\\PhysicalDrive0", "\\no-drive.png", "   "],
)
def test_network_device_and_relative_paths_are_refused(store, project, path):
    with pytest.raises(ValueError, match="path"):
        store.load(project.id, path=path)


def test_missing_file_and_directory_are_refused(store, project, tmp_path):
    with pytest.raises(ValueError, match="does not exist"):
        store.load(project.id, path=str(tmp_path / "missing.png"))
    with pytest.raises(ValueError, match="regular file"):
        store.load(project.id, path=str(tmp_path))


def test_size_dimension_and_frame_limits(store, project, tmp_path, monkeypatch):
    monkeypatch.setattr(assets_module, "MAX_FILE_BYTES", 100)
    with pytest.raises(ValueError, match="at most 100 bytes"):
        store.load(project.id, path=write(tmp_path, "big.png", sprite_bytes() + b"\0" * 200))
    monkeypatch.setattr(assets_module, "MAX_FILE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(assets_module, "MAX_DIMENSION", 8)
    with pytest.raises(ValueError, match="1..8 pixels"):
        store.load(project.id, data_base64=base64.b64encode(sprite_bytes()).decode())
    monkeypatch.setattr(assets_module, "MAX_DIMENSION", 8192)
    monkeypatch.setattr(assets_module, "MAX_FRAME_PIXELS", 100)
    with pytest.raises(ValueError, match="pixels per frame"):
        store.load(project.id, data_base64=base64.b64encode(sprite_bytes()).decode())
    monkeypatch.setattr(assets_module, "MAX_FRAME_PIXELS", 4096 * 4096)
    monkeypatch.setattr(assets_module, "MAX_FRAMES", 2)
    with pytest.raises(ValueError, match="at most 2 frames"):
        store.load(project.id, data_base64=base64.b64encode(animated_gif(3)).decode())


def test_unknown_project_and_ids_are_validated(store, project):
    data = base64.b64encode(sprite_bytes()).decode()
    with pytest.raises(ProjectNotFound):
        store.load("0" * 32, data_base64=data)
    with pytest.raises(ValueError, match="project_id"):
        store.load("../secrets", data_base64=data)
    with pytest.raises(ValueError, match="asset_id"):
        store.get(project.id, "..")
    with pytest.raises(AssetNotFound):
        store.get(project.id, "0" * 32)


def test_asset_of_another_project_is_not_found(store, projects, project):
    other = projects.create("Other")
    asset = store.load(project.id, data_base64=base64.b64encode(sprite_bytes()).decode())
    with pytest.raises(AssetNotFound):
        store.analyze(other.id, asset.id)
    assert store.list(other.id) == []


def test_failed_record_write_removes_the_copied_file(store, project, paths, monkeypatch):
    def fail(connection):
        raise OSError("Simulated database failure")

    monkeypatch.setattr(database, "transaction", fail)
    with pytest.raises(OSError):
        store.load(project.id, data_base64=base64.b64encode(sprite_bytes()).decode())
    assert not any((paths.root / "projects" / project.id / "assets" / "source").iterdir())


def test_analysis_reports_alpha_bbox_and_palette(store, project):
    asset = store.load(project.id, data_base64=base64.b64encode(sprite_bytes()).decode())
    result = store.analyze(project.id, asset.id)
    assert (result.width, result.height, result.frame_count, result.frames_analyzed) == (
        16, 16, 1, 1)
    assert result.has_alpha is True
    assert result.opaque_bbox == [0, 0, 9, 10]
    assert result.semi_transparent_pixels == 1
    assert result.transparent_ratio == round((256 - 25) / 256, 6)
    assert result.color_count == 3
    assert [(entry.color, entry.count) for entry in result.palette] == [
        ("#ff0000ff", 20), ("#0000ffff", 4), ("#0a141e80", 1)]


def test_analysis_of_opaque_and_empty_images(store, project):
    opaque = store.load(project.id, data_base64=base64.b64encode(
        sprite_bytes(mode="RGB")).decode())
    result = store.analyze(project.id, opaque.id)
    assert result.has_alpha is False and result.opaque_bbox == [0, 0, 16, 16]
    assert result.transparent_ratio == 0
    buffer = io.BytesIO()
    Image.new("RGBA", (4, 4), (0, 0, 0, 0)).save(buffer, "PNG")
    empty = store.load(project.id, data_base64=base64.b64encode(buffer.getvalue()).decode())
    blank = store.analyze(project.id, empty.id)
    assert blank.opaque_bbox is None and blank.color_count == 0 and blank.palette == []


def test_analysis_reports_unknown_color_count_above_limit(store, project, monkeypatch):
    monkeypatch.setattr(assets_module, "MAX_COLORS", 2)
    asset = store.load(project.id, data_base64=base64.b64encode(sprite_bytes()).decode())
    result = store.analyze(project.id, asset.id)
    assert result.color_count is None and result.palette == []


def test_mcp_asset_tools_round_trip(paths, tmp_path):
    async def exercise():
        server = build_mcp_server(paths=paths)
        names = [tool.name for tool in await server.list_tools()]
        assert names == ["get_version", "create_project", "list_projects", "get_project",
                         "load_sprite", "list_assets", "analyze_sprite",
                         "get_job", "list_jobs", "cancel_job", "retry_job",
                         "generate_sprite", "export_spritesheet", "export_gif",
                         "inspect_frames"]
        _, project = await server.call_tool("create_project", {"name": "Knight"})
        _, asset = await server.call_tool(
            "load_sprite",
            {"project_id": project["id"], "path": write(tmp_path, "knight.png", sprite_bytes())},
        )
        _, listed = await server.call_tool("list_assets", {"project_id": project["id"]})
        assert [a["id"] for a in listed["assets"]] == [asset["id"]]
        _, analysis = await server.call_tool(
            "analyze_sprite", {"project_id": project["id"], "asset_id": asset["id"]})
        assert analysis["opaque_bbox"] == [0, 0, 9, 10]

    asyncio.run(exercise())
