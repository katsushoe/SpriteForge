"""CLI commands for the same project, asset, job, generation, export and inspection operations as
the MCP tools (`server.py`).

Each command calls the same store method as its MCP tool, so validation, limits, results and errors
match. Results are printed as one JSON object on stdout. A request the store rejects (bad input,
unknown ID, provider not enabled) prints `{"state": "error", ...}` on stderr and exits with 1.

Jobs are only queued here; the running HTTP daemon picks them up from the database, as it does for
jobs queued over STDIO.
"""

import argparse
import base64
import json
import sys
from typing import get_args

from pydantic import BaseModel

from spriteforge_mcp.config import Paths
from spriteforge_mcp.generation import ProviderName
from spriteforge_mcp.jobs import JobState

# MCP tool -> CLI command. `get_version` is `spriteforge --version`.
TOOL_COMMANDS = {
    "get_version": "--version",
    "create_project": "project create",
    "list_projects": "project list",
    "get_project": "project get",
    "load_sprite": "asset load",
    "list_assets": "asset list",
    "analyze_sprite": "asset analyze",
    "get_job": "job get",
    "list_jobs": "job list",
    "cancel_job": "job cancel",
    "retry_job": "job retry",
    "generate_sprite": "generate",
    "export_spritesheet": "export spritesheet",
    "export_gif": "export gif",
    "inspect_frames": "inspect",
}
COMMANDS = {"project", "asset", "job", "generate", "export", "inspect"}


def add_parsers(commands) -> None:
    project = commands.add_parser("project", help="Create, list and show sprite projects")
    actions = project.add_subparsers(dest="action", required=True)
    create = actions.add_parser("create", help="Create a project (MCP: create_project)")
    create.add_argument("name")
    create.add_argument("--description", default="")
    actions.add_parser("list", help="List projects, oldest first (MCP: list_projects)")
    actions.add_parser("get", help="Show one project (MCP: get_project)").add_argument(
        "project_id"
    )

    asset = commands.add_parser("asset", help="Import, list and analyze sprite images")
    actions = asset.add_subparsers(dest="action", required=True)
    load = actions.add_parser(
        "load", help="Import a PNG, GIF, WebP or BMP image unchanged (MCP: load_sprite)"
    )
    load.add_argument("project_id")
    load.add_argument(
        "path", help="Absolute path on a local drive, or - to read the image from stdin"
    )
    load.add_argument("--name", help="Asset name (default: the file name)")
    actions.add_parser("list", help="List a project's assets (MCP: list_assets)").add_argument(
        "project_id"
    )
    analyze = actions.add_parser("analyze", help="Measure the first frame (MCP: analyze_sprite)")
    analyze.add_argument("project_id")
    analyze.add_argument("asset_id")

    job = commands.add_parser("job", help="Show, list, cancel and retry jobs")
    actions = job.add_subparsers(dest="action", required=True)
    actions.add_parser("get", help="Show a job (MCP: get_job)").add_argument("job_id")
    listing = actions.add_parser("list", help="List jobs, newest first (MCP: list_jobs)")
    listing.add_argument("--project-id")
    listing.add_argument("--state", choices=get_args(JobState))
    listing.add_argument("--limit", type=int, default=50, help="1..200 (default 50)")
    actions.add_parser("cancel", help="Cancel a job (MCP: cancel_job)").add_argument("job_id")
    actions.add_parser("retry", help="Queue a finished job again (MCP: retry_job)").add_argument(
        "job_id"
    )

    generate = commands.add_parser(
        "generate", help="Queue a sprite generation job (MCP: generate_sprite)"
    )
    generate.add_argument("project_id")
    generate.add_argument("prompt")
    generate.add_argument("--width", type=int, default=32)
    generate.add_argument("--height", type=int, default=32)
    generate.add_argument("--frames", type=int, default=1)
    generate.add_argument("--frame-duration-ms", type=int, default=100)
    generate.add_argument("--seed", type=int)
    generate.add_argument("--provider", choices=get_args(ProviderName), default="mock")
    generate.add_argument("--name")

    export = commands.add_parser("export", help="Export a sprite sheet or a GIF")
    actions = export.add_subparsers(dest="action", required=True)
    sheet = actions.add_parser(
        "spritesheet", help="PNG sheet plus JSON frame data (MCP: export_spritesheet)"
    )
    sheet.add_argument("project_id")
    sheet.add_argument("asset_ids", nargs="+")
    sheet.add_argument("--columns", type=int)
    sheet.add_argument("--padding", type=int, default=0)
    sheet.add_argument("--scale", type=int, default=1)
    gif = actions.add_parser("gif", help="Looping GIF of one asset (MCP: export_gif)")
    gif.add_argument("project_id")
    gif.add_argument("asset_id")
    gif.add_argument("--scale", type=int, default=1)

    inspect = commands.add_parser(
        "inspect", help="Check every frame of an asset (MCP: inspect_frames)"
    )
    inspect.add_argument("project_id")
    inspect.add_argument("asset_id")
    inspect.add_argument("--tolerance-px", type=int, default=1)


def perform(args: argparse.Namespace, paths: Paths) -> BaseModel:
    from spriteforge_mcp.assets import AssetList, AssetStore
    from spriteforge_mcp.jobs import JobList, JobStore
    from spriteforge_mcp.projects import ProjectList, ProjectStore

    paths.initialize()
    projects = ProjectStore(paths)
    command, action = args.command, getattr(args, "action", None)
    if command == "project":
        if action == "create":
            return projects.create(args.name, args.description)
        if action == "list":
            return ProjectList(projects=projects.list())
        return projects.get(args.project_id)
    assets = AssetStore(projects)
    if command == "asset":
        if action == "load":
            if args.path == "-":
                data = base64.b64encode(sys.stdin.buffer.read()).decode("ascii")
                return assets.load(args.project_id, None, data, args.name)
            return assets.load(args.project_id, args.path, None, args.name)
        if action == "list":
            return AssetList(assets=assets.list(args.project_id))
        return assets.analyze(args.project_id, args.asset_id)
    jobs = JobStore(projects)
    if command == "job":
        if action == "get":
            return jobs.get(args.job_id)
        if action == "list":
            return JobList(jobs=jobs.list(args.project_id, args.state, args.limit))
        if action == "cancel":
            return jobs.cancel(args.job_id)
        return jobs.retry(args.job_id)
    if command == "generate":
        from spriteforge_mcp.generation import request_params

        params = request_params(
            args.prompt,
            args.width,
            args.height,
            args.frames,
            args.frame_duration_ms,
            args.seed,
            args.provider,
            args.name,
            paths,
        )
        return jobs.submit(args.project_id, "generate_sprite", params)
    if command == "export":
        from spriteforge_mcp.exports import Exporter

        exporter = Exporter(assets)
        if action == "spritesheet":
            return exporter.spritesheet(
                args.project_id, args.asset_ids, args.columns, args.padding, args.scale
            )
        return exporter.gif(args.project_id, args.asset_id, args.scale)
    from spriteforge_mcp.inspection import Inspector

    return Inspector(assets).inspect(args.project_id, args.asset_id, args.tolerance_px)


def run(args: argparse.Namespace, paths: Paths, emit) -> int:
    try:
        result = perform(args, paths)
    except (ValueError, LookupError) as error:
        # The same messages the MCP tools return; they name fields and limits, not secrets.
        error_output = {"state": "error", "error": type(error).__name__, "message": str(error)}
        print(json.dumps(error_output, ensure_ascii=False), file=sys.stderr)
        return 1
    emit(result.model_dump(mode="json"))
    return 0
