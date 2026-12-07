import asyncio
import io
import time

import pytest
from PIL import Image
from pydantic import ValidationError

from spriteforge_mcp.assets import AssetStore
from spriteforge_mcp.config import Paths
from spriteforge_mcp.generation import (
    GenerationRequest,
    MockProvider,
    encode,
    handlers,
    request_params,
)
from spriteforge_mcp.jobs import JobRunner, JobStore
from spriteforge_mcp.projects import ProjectStore
from spriteforge_mcp.server import build_mcp_server


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path / "data")


@pytest.fixture
def jobs(paths):
    return JobStore(ProjectStore(paths))


@pytest.fixture
def project(jobs):
    return jobs.projects.create("Knight").id


@pytest.fixture
def runner(jobs):
    runner = JobRunner(jobs, handlers(AssetStore(jobs.projects)), poll_seconds=0.02)
    runner.start()
    yield runner
    runner.stop(10)


def wait_finished(jobs, job_id):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        job = jobs.get(job_id)
        if job.state not in ("queued", "running"):
            return job
        time.sleep(0.02)
    pytest.fail("job did not finish")


def render(**values):
    request = GenerationRequest(**{"prompt": "knight", "seed": 7, **values})
    return MockProvider().generate(request, lambda *args, **kwargs: None)


def test_request_params_choose_and_keep_a_seed():
    params = request_params("knight", 16, 24, 2, 80, None, "mock", None)
    assert 0 <= params["seed"] <= 2**31 - 1
    assert params | {"seed": 0} == {
        "prompt": "knight", "width": 16, "height": 24, "frames": 2, "frame_duration_ms": 80,
        "seed": 0, "provider": "mock", "name": None,
    }


@pytest.mark.parametrize(
    "values",
    [
        {"prompt": " "},
        {"prompt": "x" * 1001},
        {"prompt": "a\x00b"},
        {"width": 7},
        {"height": 257},
        {"frames": 0},
        {"frames": 17},
        {"frame_duration_ms": 19},
        {"seed": -1},
        {"seed": 2**31},
        {"provider": "other"},
        {"unknown": 1},
    ],
)
def test_request_rejects_out_of_range_values(values):
    with pytest.raises(ValidationError):
        GenerationRequest(**{"prompt": "knight", "seed": 1, **values})


def test_mock_provider_is_deterministic_and_depends_on_prompt():
    first, again = render(frames=3), render(frames=3)
    assert [f.tobytes() for f in first] == [f.tobytes() for f in again]
    assert render(prompt="slime")[0].tobytes() != first[0].tobytes()
    assert render(seed=8)[0].tobytes() != first[0].tobytes()


@pytest.mark.parametrize("width,height", [(8, 8), (9, 17), (32, 32), (256, 64)])
def test_mock_frames_are_transparent_symmetric_and_distinct(width, height):
    frames = render(width=width, height=height, frames=4)
    assert len({frame.tobytes() for frame in frames}) == 4
    for frame in frames:
        assert frame.size == (width, height) and frame.mode == "RGBA"
        assert frame.getpixel((0, 0))[3] == 0
        assert frame.getchannel("A").getbbox() is not None
        assert frame.tobytes() == frame.transpose(Image.Transpose.FLIP_LEFT_RIGHT).tobytes()


def test_encode_keeps_every_frame_as_animated_png():
    frames = render(frames=16, width=8, height=8)
    with Image.open(io.BytesIO(encode(frames, 120))) as image:
        assert image.format == "PNG" and image.n_frames == 16
        assert image.info["duration"] == 120


def test_generation_job_adds_an_asset(jobs, project, runner):
    params = request_params("knight", 24, 16, 2, 100, 42, "mock", None)
    job = wait_finished(jobs, jobs.submit(project, "generate_sprite", params).id)
    assert job.state == "succeeded" and job.percent == 100
    assert job.result | {"asset_id": ""} == {
        "asset_id": "", "provider": "mock", "seed": 42, "width": 24, "height": 16, "frames": 2,
    }
    asset = AssetStore(jobs.projects).get(project, job.result["asset_id"])
    assert asset.name == "mock-42.png" and asset.format == "PNG" and asset.frame_count == 2


def test_same_request_returns_the_same_asset(jobs, project, runner):
    params = request_params("knight", 16, 16, 1, 100, 5, "mock", "hero.png")
    first = wait_finished(jobs, jobs.submit(project, "generate_sprite", params).id)
    second = wait_finished(jobs, jobs.submit(project, "generate_sprite", params).id)
    assert first.result["asset_id"] == second.result["asset_id"]
    assert AssetStore(jobs.projects).get(project, first.result["asset_id"]).name == "hero.png"


def test_invalid_stored_request_fails_without_details(jobs, project, runner):
    job = wait_finished(jobs, jobs.submit(project, "generate_sprite", {"prompt": ""}).id)
    assert job.state == "failed" and job.error == "the stored generation request is invalid"


def test_mcp_generate_sprite_queues_a_job(paths):
    async def exercise():
        server = build_mcp_server(paths=paths)
        _, project = await server.call_tool("create_project", {"name": "Knight"})
        _, job = await server.call_tool(
            "generate_sprite", {"project_id": project["id"], "prompt": "knight", "frames": 2}
        )
        assert job["state"] == "queued" and job["kind"] == "generate_sprite"
        assert job["params"]["frames"] == 2 and isinstance(job["params"]["seed"], int)
        with pytest.raises(Exception, match="width"):
            await server.call_tool(
                "generate_sprite", {"project_id": project["id"], "prompt": "k", "width": 4}
            )

    asyncio.run(exercise())
