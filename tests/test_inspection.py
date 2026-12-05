import asyncio

import pytest
from PIL import Image

from spriteforge_mcp.assets import AssetNotFound, AssetStore
from spriteforge_mcp.config import Paths
from spriteforge_mcp.generation import encode
from spriteforge_mcp.inspection import Inspector
from spriteforge_mcp.projects import ProjectStore
from spriteforge_mcp.server import build_mcp_server

RED, BLUE, HALF = (200, 0, 0, 255), (0, 0, 200, 255), (200, 0, 0, 128)


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path / "data")


@pytest.fixture
def assets(paths):
    return AssetStore(ProjectStore(paths))


@pytest.fixture
def project(assets):
    return assets.projects.create("Knight").id


def block(x, y, color=RED, size=(16, 16), extra=None):
    """A 4x4 block with its top-left corner at (x, y) on a transparent canvas."""
    image = Image.new("RGBA", size, (0, 0, 0, 0))
    image.paste(color, (x, y, x + 4, y + 4))
    if extra:
        image.putpixel(*extra)
    return image


def inspect(assets, project, frames, **options):
    asset = assets.add(project, encode(frames, 80), "walk")
    return Inspector(assets).inspect(project, asset.id, **options)


def codes(report):
    return {issue.code: issue.frames for issue in report.issues}


def test_steady_animation_has_no_issues(assets, project):
    # One pixel of bob stays within the default tolerance. The extra pixel above the block keeps
    # frame 2 distinct from frame 0 without moving its center or bottom edge.
    report = inspect(assets, project, [block(4, 8), block(4, 7), block(4, 8, extra=((5, 7), RED))])
    assert report.frame_count == 3 and (report.width, report.height) == (16, 16)
    assert report.frames[0].opaque_bbox == [4, 8, 8, 12]
    assert report.frames[0].duration_ms == 80
    assert [f.baseline_dy for f in report.frames] == [0, -1, 0]
    assert codes(report) == {}


def test_problems_are_reported_by_frame(assets, project):
    empty = Image.new("RGBA", (16, 16), (9, 9, 9, 0))  # hidden RGB must not count
    frames = [block(4, 8), block(10, 8), block(4, 4), empty, block(4, 8, BLUE),
              block(4, 8, extra=((5, 7), HALF))]  # above the block: no drift, only semi alpha
    report = inspect(assets, project, frames)
    assert codes(report) == {
        "empty_frame": [3],
        "anchor_drift": [1],
        "baseline_drift": [2],
        "palette_drift": [4, 5],
        "semi_transparency": [5],
    }
    assert report.frames[1].anchor_dx == 6
    assert report.frames[4].new_colors == 1 and report.frames[3].color_count == 0


def test_duplicates_point_to_the_first_copy(assets, project):
    # Encoders merge identical neighbours, so the repeat is not adjacent.
    report = inspect(assets, project, [block(4, 8), block(5, 8), block(4, 8)])
    assert [f.duplicate_of for f in report.frames] == [None, None, 0]
    assert codes(report)["duplicate_frame"] == [2]


def test_tolerance_and_validation(assets, project):
    frames = [block(4, 8), block(4, 5)]
    assert "baseline_drift" not in codes(inspect(assets, project, frames, tolerance_px=3))
    assert "baseline_drift" in codes(inspect(assets, project, frames, tolerance_px=0))
    asset = assets.add(project, encode([block(1, 1)], 100), "still")
    with pytest.raises(ValueError, match="tolerance_px"):
        Inspector(assets).inspect(project, asset.id, tolerance_px=65)
    other = assets.projects.create("Other").id
    with pytest.raises(AssetNotFound):
        Inspector(assets).inspect(other, asset.id)


def test_still_image_has_one_frame(assets, project):
    report = inspect(assets, project, [block(0, 0)])
    assert report.frame_count == 1 and report.frames[0].duplicate_of is None
    assert report.frames[0].duration_ms is None and codes(report) == {}


def test_mcp_inspect_frames(paths, assets, project):
    async def exercise():
        server = build_mcp_server(paths=paths)
        asset = assets.add(project, encode([block(4, 8), block(4, 2)], 100), "jump")
        _, report = await server.call_tool(
            "inspect_frames", {"project_id": project, "asset_id": asset.id})
        assert report["issues"] == [
            {"code": "baseline_drift", "frames": [0, 1],
             "detail": "bottom edge of the visible pixels moves more than 1 px"}]

    asyncio.run(exercise())
