import asyncio
import base64
import io
import json
import time

import httpx
import pytest
from PIL import Image

from spriteforge_mcp import cli, pixellab
from spriteforge_mcp.assets import AssetStore
from spriteforge_mcp.config import Paths
from spriteforge_mcp.generation import (
    GenerationRequest,
    available_providers,
    generation_handler,
    request_params,
)
from spriteforge_mcp.jobs import JobError, JobRunner, JobStore
from spriteforge_mcp.projects import ProjectStore
from spriteforge_mcp.server import build_mcp_server

TOKEN = "test-token-not-real"


@pytest.fixture
def paths(tmp_path):
    paths = Paths(tmp_path / "data")
    paths.initialize()
    return paths


def enable(paths, token=True):
    paths.settings_file.write_text('mcp_auth = "oauth"\n', encoding="utf-8")
    if token:
        pixellab.store_token(paths, TOKEN)


def png(width, height, fmt="PNG"):
    buffer = io.BytesIO()
    Image.new("RGBA", (width, height), (255, 0, 0, 255)).save(buffer, fmt)
    return buffer.getvalue()


def ok_response(width=32, height=32, fmt="PNG", prefix=True):
    encoded = base64.b64encode(png(width, height, fmt)).decode()
    image = ("data:image/png;base64," if prefix else "") + encoded
    return httpx.Response(200, json={"image": {"type": "base64", "base64": image},
                                     "usage": {"type": "usd", "usd": 0.008}})


def provider(paths, handler):
    seen = []

    def record(request):
        seen.append(request)
        return handler(request)

    return pixellab.PixelLabProvider(paths, paths.settings, httpx.MockTransport(record)), seen


def request(**values):
    return GenerationRequest(**{"prompt": "knight", "seed": 7, "provider": "pixellab", **values})


def generate(provider_, **values):
    return provider_.generate(request(**values), lambda *args, **kwargs: None)


def test_token_is_stored_with_dpapi_and_can_be_cleared(paths):
    pixellab.store_token(paths, f"  {TOKEN}\n")
    raw = pixellab.token_file(paths).read_bytes()
    assert TOKEN.encode() not in raw
    assert pixellab.load_token(paths) == TOKEN
    assert pixellab.clear_token(paths) is True
    assert pixellab.load_token(paths) is None and pixellab.clear_token(paths) is False


@pytest.mark.parametrize("token", ["", "   ", "x" * 4097, "tok en\n2", "トークン"])
def test_invalid_tokens_are_refused(paths, token):
    with pytest.raises(ValueError):
        pixellab.store_token(paths, token)
    assert not pixellab.token_file(paths).exists()


def test_gate_requires_oauth_and_a_token(paths):
    settings = paths.settings()
    assert "oauth" in pixellab.unavailable_reason(paths, settings)
    enable(paths, token=False)
    assert "set-key" in pixellab.unavailable_reason(paths, paths.settings())
    assert available_providers(paths, paths.settings()) == ["mock"]
    pixellab.store_token(paths, TOKEN)
    assert pixellab.unavailable_reason(paths, paths.settings()) is None
    assert available_providers(paths, paths.settings()) == ["mock", "pixellab"]


def test_gate_accepts_explicit_opt_in_without_authentication(paths):
    pixellab.store_token(paths, TOKEN)
    paths.settings_file.write_text(
        'mcp_auth = "none"\nallow_billed_without_auth = true\n', encoding="utf-8"
    )
    assert pixellab.unavailable_reason(paths, paths.settings()) is None
    assert available_providers(paths, paths.settings()) == ["mock", "pixellab"]
    paths.settings_file.write_text(
        'mcp_auth = "none"\nallow_billed_without_auth = false\n', encoding="utf-8"
    )
    assert "allow_billed_without_auth" in pixellab.unavailable_reason(paths, paths.settings())


def test_opt_in_still_needs_a_token(paths):
    paths.settings_file.write_text("allow_billed_without_auth = true\n", encoding="utf-8")
    assert "set-key" in pixellab.unavailable_reason(paths, paths.settings())


def test_request_params_refuse_pixellab_until_enabled(paths):
    with pytest.raises(ValueError, match="oauth"):
        request_params("knight", 32, 32, 1, 100, 1, "pixellab", None, paths)
    with pytest.raises(ValueError, match="data root"):
        request_params("knight", 32, 32, 1, 100, 1, "pixellab", None)
    enable(paths)
    params = request_params("knight", 32, 32, 1, 100, 1, "pixellab", None, paths)
    assert params["provider"] == "pixellab"


@pytest.mark.parametrize(
    "width,height,frames", [(32, 32, 2), (15, 64, 1), (16, 16, 1), (31, 32, 1)]
)
def test_request_params_enforce_pixellab_limits(paths, width, height, frames):
    enable(paths)
    with pytest.raises(ValueError, match="pixellab"):
        request_params("knight", width, height, frames, 100, 1, "pixellab", None, paths)
    request_params("knight", 16, 64, 1, 100, 1, "pixellab", None, paths)


def test_generate_sends_the_documented_request(paths):
    enable(paths)
    provider_, seen = provider(paths, lambda request: ok_response(48, 32))
    frames = generate(provider_, width=48, height=32)
    assert [(frame.size, frame.mode) for frame in frames] == [((48, 32), "RGBA")]
    sent = seen[0]
    assert sent.method == "POST" and str(sent.url) == pixellab.ENDPOINT
    assert sent.headers["authorization"] == f"Bearer {TOKEN}"
    assert json.loads(sent.content) == {
        "description": "knight", "image_size": {"width": 48, "height": 32},
        "no_background": True, "seed": 7,
    }


def test_plain_base64_is_accepted(paths):
    enable(paths)
    provider_, _ = provider(paths, lambda request: ok_response(prefix=False))
    assert generate(provider_)[0].size == (32, 32)


@pytest.mark.parametrize("status", [401, 402, 422, 429, 529, 500])
def test_http_errors_become_safe_job_errors(paths, status):
    enable(paths)
    provider_, _ = provider(paths, lambda request: httpx.Response(status, text=f"secret {TOKEN}"))
    with pytest.raises(JobError) as error:
        generate(provider_)
    assert TOKEN not in str(error.value) and "secret" not in str(error.value)
    assert str(status) in str(error.value) or status in pixellab.ERRORS


@pytest.mark.parametrize(
    "response",
    [
        lambda: ok_response(64, 64),
        lambda: ok_response(fmt="GIF"),
        lambda: httpx.Response(200, json={"image": {"base64": "not base64!"}}),
        lambda: httpx.Response(200, json={"usage": {}}),
        lambda: httpx.Response(200, text="<html>"),
        lambda: httpx.Response(200, content=b"x" * (pixellab.MAX_RESPONSE + 1)),
    ],
)
def test_unexpected_responses_are_rejected(paths, response):
    enable(paths)
    provider_, _ = provider(paths, lambda request: response())
    with pytest.raises(JobError, match="PixelLab returned"):
        generate(provider_)


def test_network_failures_become_job_errors(paths):
    enable(paths)

    def fail(request):
        raise httpx.ConnectError("boom", request=request)

    def slow(request):
        raise httpx.ReadTimeout("slow", request=request)

    with pytest.raises(JobError, match="reached"):
        generate(provider(paths, fail)[0])
    with pytest.raises(JobError, match="in time"):
        generate(provider(paths, slow)[0])


def test_gate_is_checked_again_when_the_job_runs(paths):
    enable(paths)
    provider_, seen = provider(paths, lambda request: ok_response())
    paths.settings_file.write_text('mcp_auth = "none"\n', encoding="utf-8")
    with pytest.raises(JobError, match="oauth"):
        generate(provider_)
    enable(paths, token=False)
    pixellab.clear_token(paths)
    with pytest.raises(JobError, match="set-key"):
        generate(provider_)
    assert seen == []


def test_pixellab_job_adds_an_asset(paths):
    enable(paths)
    jobs = JobStore(ProjectStore(paths))
    project = jobs.projects.create("Knight").id
    provider_, _ = provider(paths, lambda request: ok_response(32, 48))
    assets = AssetStore(jobs.projects)
    runner = JobRunner(
        jobs, {"generate_sprite": generation_handler(assets, {"pixellab": provider_})},
        poll_seconds=0.02,
    )
    runner.start()
    try:
        params = request_params("knight", 32, 48, 1, 100, 9, "pixellab", None, paths)
        job_id = jobs.submit(project, "generate_sprite", params).id
        deadline = time.monotonic() + 30
        while jobs.get(job_id).state in ("queued", "running") and time.monotonic() < deadline:
            time.sleep(0.02)
        job = jobs.get(job_id)
    finally:
        runner.stop(10)
    assert job.state == "succeeded"
    assert job.result | {"asset_id": ""} == {
        "asset_id": "", "provider": "pixellab", "seed": 9, "width": 32, "height": 48, "frames": 1,
    }
    assert assets.get(project, job.result["asset_id"]).name == "pixellab-9.png"


def test_mcp_tool_refuses_pixellab_while_disabled(paths):
    async def exercise():
        server = build_mcp_server(paths=paths)
        _, project = await server.call_tool("create_project", {"name": "Knight"})
        with pytest.raises(Exception, match="oauth"):
            await server.call_tool(
                "generate_sprite",
                {"project_id": project["id"], "prompt": "knight", "provider": "pixellab"},
            )

    asyncio.run(exercise())


def test_cli_set_key_reads_a_hidden_prompt(paths, monkeypatch, capsys):
    monkeypatch.setattr("getpass.getpass", lambda prompt: TOKEN)
    assert cli.main(["--data-root", str(paths.root), "provider", "set-key", "pixellab"]) == 0
    output = capsys.readouterr().out
    assert TOKEN not in output and json.loads(output)["token_stored"] is True
    assert pixellab.load_token(paths) == TOKEN
    assert cli.main(["--data-root", str(paths.root), "provider", "status"]) == 0
    status = json.loads(capsys.readouterr().out)
    assert status["pixellab"]["token_stored"] is True and status["available"] == ["mock"]
    assert cli.main(["--data-root", str(paths.root), "provider", "clear-key", "pixellab"]) == 0
    assert json.loads(capsys.readouterr().out)["token_removed"] is True
