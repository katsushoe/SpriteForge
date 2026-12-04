import asyncio
import threading
import time

import pytest

from spriteforge_mcp import jobs as jobs_module
from spriteforge_mcp.config import Paths
from spriteforge_mcp.jobs import JobError, JobNotFound, JobRunner, JobStore
from spriteforge_mcp.projects import ProjectNotFound, ProjectStore
from spriteforge_mcp.server import build_mcp_server


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path / "data")


@pytest.fixture
def store(paths):
    return JobStore(ProjectStore(paths))


@pytest.fixture
def project(store):
    return store.projects.create("Knight").id


@pytest.fixture
def run(store):
    """Start a runner with the given handlers and stop it after the test."""
    runners = []

    def start(**handlers):
        runner = JobRunner(store, handlers, poll_seconds=0.02)
        runners.append(runner)
        runner.start()
        return runner

    yield start
    for runner in runners:
        runner.stop(10)


def wait_for(store, job_id, *states):
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        job = store.get(job_id)
        if job.state in states:
            return job
        time.sleep(0.02)
    pytest.fail(f"job stayed {job.state}")


def wait_until_cancelled(context):
    while True:
        context.progress("waiting", 1, 4)
        time.sleep(0.02)


def test_submitted_job_is_persistent_and_listed(store, project, paths):
    first = store.submit(project, "draw", {"prompt": "騎士"})
    second = store.submit(project, "draw", {})
    assert first.state == "queued" and first.percent is None
    reopened = JobStore(ProjectStore(paths))
    assert reopened.get(first.id) == first and first.params == {"prompt": "騎士"}
    assert [job.id for job in reopened.list()] == [second.id, first.id]
    assert [job.id for job in reopened.list(project, "queued", limit=1)] == [second.id]
    assert reopened.list(state="failed") == []
    assert reopened.counts() == {"active_jobs": 0, "queued_jobs": 2}


def test_invalid_input_is_rejected(store, project, monkeypatch):
    with pytest.raises(ValueError, match="job_id"):
        store.get("../secrets")
    with pytest.raises(JobNotFound):
        store.cancel("0" * 32)
    with pytest.raises(ProjectNotFound):
        store.submit("0" * 32, "draw", {})
    with pytest.raises(ValueError, match="kind"):
        store.submit(project, "Draw it", {})
    with pytest.raises(ValueError, match="bytes"):
        store.submit(project, "draw", {"prompt": "x" * jobs_module.MAX_PARAMS_BYTES})
    with pytest.raises(ValueError, match="limit"):
        store.list(limit=0)
    with pytest.raises(ValueError, match="state"):
        store.list(state="unknown")
    monkeypatch.setattr(jobs_module, "MAX_QUEUED", 1)
    store.submit(project, "draw", {})
    with pytest.raises(ValueError, match="full"):
        store.submit(project, "draw", {})


def test_runner_executes_in_order_and_records_progress(store, project, run):
    order = []

    def draw(context):
        order.append(context.job.id)
        context.progress("drawing", 1, 4)
        assert store.get(context.job.id).percent == 25
        return {"frames": 4}

    ids = [store.submit(project, "draw", {}).id for _ in range(3)]
    run(draw=draw)
    job = wait_for(store, ids[-1], "succeeded", "failed")
    assert order == ids
    assert (job.state, job.result, job.percent, job.stage) == (
        "succeeded", {"frames": 4}, 100, "drawing")
    assert job.started_at and job.finished_at
    assert store.cancel(job.id) == job
    with pytest.raises(ValueError, match="retried"):
        store.retry(job.id)


def test_failures_store_only_safe_messages(store, project, run):
    def known(context):
        raise JobError("provider refused the prompt")

    def unexpected(context):
        raise RuntimeError("token=secret-value")

    ids = [store.submit(project, kind, {}).id for kind in ("known", "unexpected", "missing")]
    run(known=known, unexpected=unexpected)
    errors = [wait_for(store, job_id, "failed").error for job_id in ids]
    assert errors[0] == "provider refused the prompt"
    assert "RuntimeError" in errors[1] and "secret-value" not in errors[1]
    assert errors[2] == "Unsupported job kind: missing"


def test_cancel_queued_job_never_runs(store, project):
    job = store.submit(project, "draw", {})
    assert store.cancel(job.id).state == "cancelled"
    assert store.claim() is None


def test_cancel_running_job_stops_at_next_check(store, project, run):
    job = store.submit(project, "draw", {})
    run(draw=wait_until_cancelled)
    wait_for(store, job.id, "running")
    assert store.cancel(job.id).state in ("cancel_requested", "cancelled")
    cancelled = wait_for(store, job.id, "cancelled")
    assert cancelled.error is None and cancelled.finished_at


def test_retry_creates_one_new_job(store, project):
    original = store.submit(project, "draw", {"seed": 7})
    with pytest.raises(ValueError, match="retried"):
        store.retry(original.id)
    store.cancel(original.id)
    retried = store.retry(original.id)
    assert retried.id != original.id and retried.state == "queued"
    assert (retried.retry_of, retried.params) == (original.id, {"seed": 7})
    assert store.retry(original.id) == retried


def test_restart_closes_unfinished_jobs_and_keeps_queued_ones(store, project):
    running, cancelling, queued = (store.submit(project, "draw", {}) for _ in range(3))
    assert store.claim().id == running.id
    assert store.claim().id == cancelling.id
    store.cancel(cancelling.id)
    assert store.interrupt_active() == 2
    assert [store.get(job.id).state for job in (running, cancelling, queued)] == [
        "interrupted", "cancelled", "queued"]
    store.finish(running.id, "succeeded", result={})
    assert store.get(running.id).state == "interrupted"


def test_stopping_interrupts_running_job(store, project, run):
    job = store.submit(project, "draw", {})
    runner = run(draw=wait_until_cancelled)
    wait_for(store, job.id, "running")
    assert runner.status() == {"active_jobs": 1, "queued_jobs": 0, "jobs_available": True}
    runner.stop(10)
    assert store.get(job.id).state == "interrupted"
    assert runner.status()["jobs_available"] is False


def test_stop_does_not_wait_for_unresponsive_handler(store, project, run):
    release = threading.Event()
    job = store.submit(project, "draw", {})
    runner = run(draw=lambda context: release.wait(30) and {})
    try:
        wait_for(store, job.id, "running")
        runner.stop(0.1)
        assert store.get(job.id).state == "interrupted"
    finally:
        release.set()


def test_unusable_database_leaves_jobs_unavailable(store, run, monkeypatch):
    def fail():
        raise OSError("Simulated database error")

    monkeypatch.setattr(store, "interrupt_active", fail)
    assert run().status()["jobs_available"] is False


def test_mcp_job_tools(paths, store, project):
    async def exercise():
        server = build_mcp_server(paths=paths)
        job = store.submit(project, "draw", {})
        _, fetched = await server.call_tool("get_job", {"job_id": job.id})
        assert fetched["state"] == "queued"
        _, cancelled = await server.call_tool("cancel_job", {"job_id": job.id})
        assert cancelled["state"] == "cancelled"
        _, retried = await server.call_tool("retry_job", {"job_id": job.id})
        _, listed = await server.call_tool("list_jobs", {"state": "queued"})
        assert [item["id"] for item in listed["jobs"]] == [retried["id"]]

    asyncio.run(exercise())
