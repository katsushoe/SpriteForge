import asyncio
import io
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from spriteforge_mcp import content_cli
from spriteforge_mcp.cli import main
from spriteforge_mcp.config import Paths
from spriteforge_mcp.server import build_mcp_server


def png(size=(16, 16), frames=1) -> bytes:
    images = []
    for index in range(frames):
        image = Image.new("RGBA", size, (0, 0, 0, 0))
        for x in range(size[0] // 4, size[0] * 3 // 4):
            image.putpixel((x, size[1] // 2), (255, 40 * index, 0, 255))
        images.append(image)
    buffer = io.BytesIO()
    images[0].save(
        buffer, "PNG", save_all=frames > 1, append_images=images[1:], duration=100, loop=0
    )
    return buffer.getvalue()


@pytest.fixture
def cli(tmp_path, capsys):
    root = str(tmp_path / "data")

    def run(*arguments, expect=0):
        code = main(["--data-root", root, *arguments])
        captured = capsys.readouterr()
        assert code == expect, captured
        # Results go to stdout, rejected requests only to stderr.
        assert not (captured.err if expect == 0 else captured.out)
        return json.loads(captured.out if expect == 0 else captured.err)

    return run


@pytest.fixture
def project(cli):
    return cli("project", "create", "Hero", "--description", "Main character")["id"]


@pytest.fixture
def sprite(tmp_path):
    path = tmp_path / "hero.png"
    path.write_bytes(png(frames=2))
    return path


def test_every_mcp_tool_has_a_cli_command(tmp_path):
    server = build_mcp_server(paths=Paths(tmp_path / "data"))
    tools = {tool.name for tool in asyncio.run(server.list_tools())}
    assert tools == set(content_cli.TOOL_COMMANDS)


def test_projects(cli, project):
    assert cli("project", "get", project)["description"] == "Main character"
    assert [item["id"] for item in cli("project", "list")["projects"]] == [project]


def test_assets_from_path_and_stdin(cli, project, sprite, monkeypatch):
    first = cli("asset", "load", project, str(sprite))
    assert first["name"] == "hero.png" and first["frame_count"] == 2
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(png(size=(8, 8)))))
    second = cli("asset", "load", project, "-", "--name", "small")
    assert second["name"] == "small" and second["width"] == 8
    listed = cli("asset", "list", project)["assets"]
    # Listed by created_at, then id: two loads within the same clock tick may swap.
    assert sorted(item["id"] for item in listed) == sorted([first["id"], second["id"]])
    analysis = cli("asset", "analyze", project, first["id"])
    assert analysis["opaque_bbox"] == [4, 8, 12, 9]


def test_generate_queues_a_job_that_can_be_cancelled_and_retried(cli, project):
    job = cli("generate", project, "a small knight", "--frames", "2", "--seed", "7")
    assert job["state"] == "queued" and job["kind"] == "generate_sprite"
    assert cli("job", "get", job["id"])["id"] == job["id"]
    assert [item["id"] for item in cli("job", "list", "--project-id", project)["jobs"]] == [
        job["id"]
    ]
    assert cli("job", "cancel", job["id"])["state"] == "cancelled"
    retried = cli("job", "retry", job["id"])
    assert retried["id"] != job["id"] and retried["state"] == "queued"
    assert len(cli("job", "list", "--state", "queued")["jobs"]) == 1


def test_exports_and_inspection(cli, project, sprite):
    asset = cli("asset", "load", project, str(sprite))["id"]
    sheet = cli("export", "spritesheet", project, asset, "--scale", "2")
    assert sheet["path"].endswith(".png") and sheet["metadata_path"].endswith(".json")
    gif = cli("export", "gif", project, asset)
    assert gif["path"].endswith(".gif")
    report = cli("inspect", project, asset, "--tolerance-px", "0")
    assert len(report["frames"]) == 2


@pytest.mark.parametrize(
    ("arguments", "error"),
    [
        (("project", "get", "0" * 32), "ProjectNotFound"),
        (("project", "get", "not-an-id"), "ValueError"),
        (("job", "list", "--limit", "0"), "ValueError"),
        (("project", "create", ""), "ValueError"),
    ],
)
def test_rejected_requests_print_an_error_and_exit_1(cli, arguments, error):
    result = cli(*arguments, expect=1)
    assert result["state"] == "error" and result["error"] == error and result["message"]


def test_billed_provider_needs_the_same_opt_in_as_mcp(cli, project):
    result = cli("generate", project, "a knight", "--provider", "pixellab", expect=1)
    assert result["state"] == "error" and "pixellab" in result["message"].lower()
