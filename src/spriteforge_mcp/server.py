"""Shared MCP registry and authenticated loopback HTTP host."""

import asyncio
import hmac
import os
import secrets
import time
from contextlib import asynccontextmanager

import uvicorn
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Mount, Route

from spriteforge_mcp import __version__
from spriteforge_mcp.assets import Asset, AssetList, AssetStore, SpriteAnalysis
from spriteforge_mcp.config import Paths, Settings, write_json
from spriteforge_mcp.exports import Export, Exporter
from spriteforge_mcp.generation import ProviderName, handlers, request_params
from spriteforge_mcp.inspection import FrameInspection, Inspector
from spriteforge_mcp.jobs import Job, JobList, JobRunner, JobState, JobStore
from spriteforge_mcp.logging_config import configure_logging
from spriteforge_mcp.oauth import CONSENT_PATH, LoopbackOAuthProvider, auth_settings
from spriteforge_mcp.projects import Project, ProjectList, ProjectStore
from spriteforge_mcp.security import local_token, singleton

# Reachable without the local token. In oauth mode /mcp authenticates inside FastMCP.
OAUTH_PATHS = {"/authorize", "/token", "/register", "/revoke", CONSENT_PATH}
PUBLIC_PATHS = {"/health", "/mcp", *OAUTH_PATHS}


class Version(BaseModel):
    name: str = "SpriteForge MCP"
    version: str = __version__


def build_mcp_server(
    provider: LoopbackOAuthProvider | None = None,
    port: int | None = None,
    paths: Paths | None = None,
) -> FastMCP:
    auth = {}
    if provider is not None and port is not None:
        auth = {"auth_server_provider": provider, "auth": auth_settings(port)}
    server = FastMCP("SpriteForge MCP", stateless_http=True, json_response=True, **auth)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False))
    def get_version() -> Version:
        """Return the running SpriteForge MCP product version."""
        return Version()

    if paths is not None:
        store = ProjectStore(paths)
        register_project_tools(server, store)
        jobs = JobStore(store)
        register_job_tools(server, jobs)
        register_generation_tools(server, jobs, paths)
        register_export_tools(server, Exporter(AssetStore(store)))
        register_inspection_tools(server, Inspector(AssetStore(store)))
    return server


def register_project_tools(server: FastMCP, store: ProjectStore) -> None:
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
    def create_project(name: str, description: str = "") -> Project:
        """Create a sprite project (name up to 100 characters, optional description).

        Returns the new project's ID, which other SpriteForge tools take as `project_id`.
        """
        return store.create(name, description)

    @server.tool(annotations=read_only)
    def list_projects() -> ProjectList:
        """List all sprite projects, oldest first."""
        return ProjectList(projects=store.list())

    @server.tool(annotations=read_only)
    def get_project(project_id: str) -> Project:
        """Get one sprite project by its 32-character hexadecimal ID."""
        return store.get(project_id)

    assets = AssetStore(store)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
    def load_sprite(
        project_id: str,
        path: str | None = None,
        data_base64: str | None = None,
        name: str | None = None,
    ) -> Asset:
        """Import a sprite image (PNG, GIF, WebP or BMP) into a project as an unchanged source.

        Give exactly one of `path` (absolute path to a file on a local drive of this PC; network
        paths are refused) or `data_base64` (the file's bytes in Base64; the whole request must stay
        within the daemon's request size limit, 1 MiB by default). Limits: 32 MiB per file, 8192
        pixels per side, 16,777,216 pixels per frame, 512 frames. Importing identical bytes into the
        same project again returns the existing asset. `name` defaults to the file name.
        """
        return assets.load(project_id, path, data_base64, name)

    @server.tool(annotations=read_only)
    def list_assets(project_id: str) -> AssetList:
        """List the assets imported into a project, oldest first."""
        return AssetList(assets=assets.list(project_id))

    @server.tool(annotations=read_only)
    def analyze_sprite(project_id: str, asset_id: str) -> SpriteAnalysis:
        """Measure an asset's first frame: size, mode, alpha, opaque bounding box, colors.

        `opaque_bbox` is [left, top, right, bottom) of pixels with alpha > 0, or null when the frame
        is fully transparent. `palette` lists up to 32 visible RGBA colors (#rrggbbaa) by pixel
        count; `color_count` is null when the frame has more than 4096 colors.
        """
        return assets.analyze(project_id, asset_id)


def register_job_tools(server: FastMCP, jobs: JobStore) -> None:
    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)

    @server.tool(annotations=read_only)
    def get_job(job_id: str) -> Job:
        """Get a job's state, progress, and its result or error.

        States: queued, running, succeeded, failed, cancel_requested, cancelled, interrupted (the
        server stopped while the job was running). `percent` is null while the total is unknown.
        """
        return jobs.get(job_id)

    @server.tool(annotations=read_only)
    def list_jobs(
        project_id: str | None = None, state: JobState | None = None, limit: int = 50
    ) -> JobList:
        """List jobs, newest first, optionally by project or state (limit 1 to 200)."""
        return JobList(jobs=jobs.list(project_id, state, limit))

    @server.tool(
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True)
    )
    def cancel_job(job_id: str) -> Job:
        """Cancel a job. A running job becomes cancel_requested and stops at its next checkpoint.

        Finished jobs are returned unchanged.
        """
        return jobs.cancel(job_id)

    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
    def retry_job(job_id: str) -> Job:
        """Queue a failed, cancelled or interrupted job again as a new job with a new ID.

        If a retry of this job is still unfinished, that job is returned instead.
        """
        return jobs.retry(job_id)


def register_generation_tools(server: FastMCP, jobs: JobStore, paths: Paths | None = None) -> None:
    @server.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False))
    def generate_sprite(
        project_id: str,
        prompt: str,
        width: int = 32,
        height: int = 32,
        frames: int = 1,
        frame_duration_ms: int = 100,
        seed: int | None = None,
        provider: ProviderName = "mock",
        name: str | None = None,
    ) -> Job:
        """Queue a job that draws a pixel-art sprite and adds it to the project as an asset.

        `prompt`: up to 1000 characters, one line. Size 8..256 pixels per side; 1..16 frames
        (more than one gives an animated PNG with `frame_duration_ms` 20..1000 per frame). `seed`
        0..2147483647 makes the result repeatable; when omitted one is chosen and kept in the job.
        Providers: `mock` (offline, deterministic placeholder art, free) and `pixellab` (pixel-art
        service billed to the user's PixelLab account; one transparent frame per job, at least
        16 pixels per side and a 32x32 area; available only when the user enabled it). Poll
        `get_job`; on success the result holds `asset_id`. Jobs run only in the HTTP daemon.
        """
        params = request_params(
            prompt, width, height, frames, frame_duration_ms, seed, provider, name, paths
        )
        return jobs.submit(project_id, "generate_sprite", params)


def register_export_tools(server: FastMCP, exporter: Exporter) -> None:
    # Encoding can take seconds, so it runs in a thread and other requests stay responsive.
    annotations = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True)

    @server.tool(annotations=annotations)
    async def export_spritesheet(
        project_id: str,
        asset_ids: list[str],
        columns: int | None = None,
        padding: int = 0,
        scale: int = 1,
    ) -> Export:
        """Export assets as one transparent PNG sheet plus JSON frame data (Aseprite array layout).

        `asset_ids`: 1..64 assets, placed frame by frame, left to right, in the given order. Cells
        have the size of the largest asset. `columns` defaults to the longest animation's frame
        count, or a square grid for still images. `padding` 0..64 transparent pixels between cells;
        `scale` 1..16 enlarges without smoothing. Limit: 8192 pixels per side, 16,777,216 in total.
        `path` is the PNG and `metadata_path` the JSON, both in the project's `assets/exports`.
        """
        return await asyncio.to_thread(
            exporter.spritesheet, project_id, asset_ids, columns, padding, scale
        )

    @server.tool(annotations=annotations)
    async def export_gif(project_id: str, asset_id: str, scale: int = 1) -> Export:
        """Export an asset as a looping GIF in the project's `assets/exports`.

        GIF limits: up to 255 colors per frame, pixels are either opaque or transparent (alpha below
        128 becomes transparent), at least 20 ms per frame. `scale` 1..16 enlarges without
        smoothing.
        """
        return await asyncio.to_thread(exporter.gif, project_id, asset_id, scale)


def register_inspection_tools(server: FastMCP, inspector: Inspector) -> None:
    @server.tool(
        annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True)
    )
    async def inspect_frames(
        project_id: str, asset_id: str, tolerance_px: int = 1
    ) -> FrameInspection:
        """Check every frame of an asset for common animation problems.

        Per frame: visible-pixel bounding box, pixel counts, colors, colors new compared with the
        first non-empty frame, and `anchor_dx`/`baseline_dy`: how far the horizontal center and
        bottom edge of the visible pixels sit from the median of all frames. `issues` lists
        empty_frame, duplicate_frame, anchor_drift and baseline_drift (beyond `tolerance_px`,
        0..64), palette_drift and semi_transparency. Pixel metrics only: they cannot tell whether
        frames show the same character.
        """
        return await asyncio.to_thread(inspector.inspect, project_id, asset_id, tolerance_px)


class HttpBoundary:
    def __init__(self, app, token: str, settings: Settings):
        self.app = app
        self.token = token
        self.settings = settings

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        path = scope["path"]
        allowed_hosts = {f"127.0.0.1:{self.settings.port}".encode(), b"127.0.0.1"}
        origin = headers.get(b"origin")
        # Only the consent form may carry an Origin, and only this daemon's own one.
        own_origin = f"http://127.0.0.1:{self.settings.port}".encode()
        origin_ok = origin is None or (path == CONSENT_PATH and origin == own_origin)
        if headers.get(b"host") not in allowed_hosts or not origin_ok:
            await JSONResponse({"error": "Host or Origin rejected"}, 403)(scope, receive, send)
            return
        public = PUBLIC_PATHS if self.settings.mcp_auth == "oauth" else {"/health", "/mcp"}
        discovery = self.settings.mcp_auth == "oauth" and path.startswith("/.well-known/")
        if path not in public and not discovery:
            supplied = headers.get(b"authorization", b"")
            expected = f"Bearer {self.token}".encode("ascii")
            if not hmac.compare_digest(supplied, expected):
                await JSONResponse({"error": "Authentication required"}, 401)(scope, receive, send)
                return
        body = bytearray()
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body.extend(message.get("body", b""))
            if len(body) > self.settings.max_request_bytes:
                await JSONResponse({"error": "Request too large"}, 413)(scope, receive, send)
                return
            if not message.get("more_body", False):
                break
        delivered = False

        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": bytes(body), "more_body": False}
            return await receive()

        await self.app(scope, replay, send)


def build_http_app(paths: Paths, settings: Settings, token: str, shutdown):
    provider = None
    routes = []
    if settings.mcp_auth == "oauth":
        provider = LoopbackOAuthProvider(paths.oauth_store, token, settings.port)
        routes.append(Route(CONSENT_PATH, provider.consent, methods=["GET", "POST"]))
    server = build_mcp_server(provider, settings.port, paths)
    mcp_app = server.streamable_http_app()
    projects = ProjectStore(paths)
    runner = JobRunner(JobStore(projects), handlers=handlers(AssetStore(projects), paths))
    instance_id = secrets.token_hex(16)
    started = time.time()
    identity = {
        "name": "SpriteForge MCP",
        "version": __version__,
        "pid": os.getpid(),
        "instance_id": instance_id,
        "started_at": started,
        "endpoint": f"http://127.0.0.1:{settings.port}/mcp",
    }

    async def health(request: Request):
        return JSONResponse({**identity, "state": "running"})

    async def status(request: Request):
        return JSONResponse(
            {
                **identity,
                "state": "running",
                "uptime_seconds": time.time() - started,
                **await asyncio.to_thread(runner.status),
            }
        )

    async def stop(request: Request):
        if request.headers.get("x-spriteforge-instance") != instance_id:
            return JSONResponse({"error": "Daemon instance changed"}, 409)
        shutdown()
        return JSONResponse({"state": "stopping", "instance_id": instance_id})

    @asynccontextmanager
    async def lifespan(app):
        async with server.session_manager.run():
            runner.start()
            try:
                write_json(paths.metadata, identity)
                yield
            finally:
                # Leave room within the CLI's own shutdown wait.
                await asyncio.to_thread(runner.stop, min(5, settings.shutdown_timeout / 2))
                paths.metadata.unlink(missing_ok=True)

    app = Starlette(
        routes=[
            Route("/health", health),
            Route("/status", status),
            Route("/control/stop", stop, methods=["POST"]),
            *routes,
            Mount("/", app=mcp_app),
        ],
        lifespan=lifespan,
    )
    return HttpBoundary(app, token, settings)


def run_http_daemon(paths: Paths, settings: Settings) -> None:
    with singleton("Daemon"):
        paths.initialize()
        token = local_token(paths, create=True)
        configure_logging(paths, token)
        config = uvicorn.Config(
            "",
            host="127.0.0.1",
            port=settings.port,
            log_config=None,
            access_log=False,
            timeout_graceful_shutdown=settings.shutdown_timeout,
        )
        server = uvicorn.Server(config)

        def shutdown():
            server.should_exit = True

        config.app = build_http_app(paths, settings, token, shutdown)
        server.run()


def run_stdio(paths: Paths) -> None:
    paths.initialize()
    configure_logging(paths)
    build_mcp_server(paths=paths).run(transport="stdio")
