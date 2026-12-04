import asyncio
import io
import json
from pathlib import Path

import pytest
from PIL import Image

from spriteforge_mcp import exports
from spriteforge_mcp.assets import AssetNotFound, AssetStore
from spriteforge_mcp.config import Paths
from spriteforge_mcp.exports import Exporter
from spriteforge_mcp.generation import encode
from spriteforge_mcp.projects import ProjectStore
from spriteforge_mcp.server import build_mcp_server

RED, GREEN, BLUE, CLEAR = (
    (255, 0, 0, 255), (0, 200, 0, 255), (0, 0, 250, 255), (0, 0, 0, 0))


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path / "data")


@pytest.fixture
def assets(paths):
    return AssetStore(ProjectStore(paths))


@pytest.fixture
def project(assets):
    return assets.projects.create("Knight").id


def frame(color, size=(4, 4)):
    """Filled with one color except for a transparent top-left pixel."""
    image = Image.new("RGBA", size, color)
    image.putpixel((0, 0), CLEAR)
    return image


def add(assets, project, colors, name, size=(4, 4), duration=120):
    return assets.add(project, encode([frame(c, size) for c in colors], duration), name).id


def test_spritesheet_places_frames_and_describes_them(assets, project):
    walk = add(assets, project, [RED, GREEN], "歩く")
    icon = add(assets, project, [BLUE], "icon", size=(2, 3))
    result = Exporter(assets).spritesheet(project, [walk, icon], padding=1, scale=2)
    folder = Path(assets.projects.folder(project)) / "assets" / "exports"
    assert Path(result.path).parent == folder
    assert (result.width, result.height, result.frame_count) == (17, 17, 3)
    with Image.open(result.path) as sheet:
        assert sheet.mode == "RGBA" and sheet.size == (17, 17)
        assert sheet.getpixel((7, 7)) == RED and sheet.getpixel((16, 7)) == GREEN
        assert sheet.getpixel((1, 1)) == CLEAR and sheet.getpixel((8, 4)) == CLEAR
        assert sheet.getpixel((3, 14)) == BLUE and sheet.getpixel((4, 14)) == CLEAR
    data = json.loads(Path(result.metadata_path).read_text(encoding="utf-8"))
    assert data["meta"]["image"] == Path(result.path).name
    assert [item["frame"] for item in data["frames"]] == [
        {"x": 0, "y": 0, "w": 8, "h": 8},
        {"x": 9, "y": 0, "w": 8, "h": 8},
        {"x": 0, "y": 9, "w": 4, "h": 6},
    ]
    assert [item["duration"] for item in data["frames"]] == [120, 120, 100]
    assert [(t["name"], t["from"], t["to"]) for t in data["meta"]["frameTags"]] == [
        ("歩く", 0, 1), ("icon", 2, 2)]


def test_exports_are_repeatable_and_keep_other_exports(assets, project):
    exporter = Exporter(assets)
    walk = add(assets, project, [RED, GREEN], "walk")
    first = exporter.spritesheet(project, [walk])
    assert exporter.spritesheet(project, [walk]) == first
    # Same pixels but different timing needs its own metadata file.
    slow = add(assets, project, [RED, GREEN], "walk", duration=500)
    assert exporter.spritesheet(project, [slow]).path != first.path
    assert exporter.spritesheet(project, [walk], columns=1).height == 8
    assert Path(first.path).exists()


def test_gif_keeps_colors_transparency_and_timing(assets, project):
    walk = add(assets, project, [RED, GREEN, BLUE], "walk")
    result = Exporter(assets).gif(project, walk, scale=3)
    with Image.open(result.path) as image:
        assert image.format == "GIF" and image.n_frames == 3 and image.size == (12, 12)
        assert image.info["loop"] == 0
        for index, color in enumerate((RED, GREEN, BLUE)):
            image.seek(index)
            assert image.info["duration"] == 120
            rgba = image.convert("RGBA")
            assert rgba.getpixel((11, 11)) == color
            assert rgba.getpixel((0, 0))[3] == 0


def test_gif_keeps_every_color_of_a_small_palette(assets, project):
    colors = [(x * 3, y * 5, (x + y) * 2, 255) for y in range(10) for x in range(20)]
    image = Image.new("RGBA", (20, 10))
    image.putdata(colors)
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    result = Exporter(assets).gif(project, assets.add(project, buffer.getvalue(), "shades").id)
    with Image.open(result.path) as gif:
        rgba = gif.convert("RGBA")
        assert [rgba.getpixel((i % 20, i // 20)) for i in range(200)] == colors


def test_invalid_requests_are_rejected(assets, project, monkeypatch):
    exporter = Exporter(assets)
    walk = add(assets, project, [RED, GREEN], "walk")
    other = assets.projects.create("Other").id
    for options in ({"padding": -1}, {"scale": 17}, {"columns": 0}):
        with pytest.raises(ValueError, match="must be"):
            exporter.spritesheet(project, [walk], **options)
    with pytest.raises(ValueError, match="asset_ids"):
        exporter.spritesheet(project, [])
    with pytest.raises(AssetNotFound):
        exporter.gif(other, walk)
    monkeypatch.setattr(exports, "MAX_FRAME_PIXELS", 31)
    with pytest.raises(ValueError, match="limit"):
        exporter.spritesheet(project, [walk])
    with pytest.raises(ValueError, match="pixels"):
        exporter.gif(project, walk)


def test_mcp_export_tools(paths, assets, project):
    async def exercise():
        server = build_mcp_server(paths=paths)
        walk = add(assets, project, [RED, GREEN], "walk")
        _, sheet = await server.call_tool(
            "export_spritesheet", {"project_id": project, "asset_ids": [walk]})
        assert (sheet["width"], sheet["height"]) == (8, 4)
        _, gif = await server.call_tool("export_gif", {"project_id": project, "asset_id": walk})
        assert gif["frame_count"] == 2 and gif["metadata_path"] is None

    asyncio.run(exercise())
