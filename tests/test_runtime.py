import asyncio
import json
import logging
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace
from unittest.mock import Mock

import httpx
import pytest
from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.client.streamable_http import streamable_http_client
from pydantic import ValidationError

from spriteforge_mcp import __version__, identity, runtime, tray
from spriteforge_mcp.config import Paths, Settings
from spriteforge_mcp.logging_config import RedactedFormatter
from spriteforge_mcp.runtime import Manager
from spriteforge_mcp.security import (
    TEST_NAMESPACE_ENV,
    AlreadyRunning,
    local_token,
    mutex_name,
    protect,
    singleton,
)
from spriteforge_mcp.server import build_http_app, build_mcp_server
from spriteforge_mcp.tray import TrayController
from spriteforge_mcp.updater import classify_release


@pytest.fixture
def paths(tmp_path):
    result = Paths(tmp_path)
    result.initialize()
    return result


@pytest.mark.parametrize("relative", ["../outside", "projects/../../outside"])
def test_managed_paths_reject_traversal(paths, relative):
    with pytest.raises(ValueError):
        paths.managed(relative)


@pytest.mark.parametrize("values", [{"port": 0}, {"host": "0.0.0.0"}, {"tray_poll_seconds": 1}])
def test_settings_reject_invalid_configuration(values):
    with pytest.raises(ValidationError):
        Settings(**values)


def test_dpapi_token_is_persistent_and_not_plaintext(paths):
    token = local_token(paths, create=True)
    assert local_token(paths) == token
    assert token.encode() not in paths.secret.read_bytes()
    assert protect(protect(b"secret"), decrypt=True) == b"secret"


def test_mutex_prevents_duplicate_daemon_and_releases():
    with singleton("TestSingleton"):
        with pytest.raises(AlreadyRunning), singleton("TestSingleton"):
            pytest.fail("Duplicate guard was acquired")
    with singleton("TestSingleton"):
        pass


def test_mutex_name_is_shared_in_production_and_isolated_in_tests(monkeypatch):
    monkeypatch.delenv(TEST_NAMESPACE_ENV)
    assert mutex_name("Daemon") == "Local\\SpriteForgeMCP_Daemon"
    with singleton("TestScoped"):
        with pytest.raises(AlreadyRunning), singleton("TestScoped"):
            pytest.fail("Duplicate guard was acquired in the same namespace")
        monkeypatch.setenv(TEST_NAMESPACE_ENV, "Other")
        assert mutex_name("Daemon") == "Local\\SpriteForgeMCP_TestOther_Daemon"
        with singleton("TestScoped"):
            pass
    monkeypatch.setenv(TEST_NAMESPACE_ENV, "bad-name")
    with pytest.raises(ValueError):
        mutex_name("Daemon")


def test_logs_redact_token_and_bearer_including_exceptions():
    formatter = RedactedFormatter("secret-token")
    record = logging.LogRecord(
        "test", logging.ERROR, "test.py", 1, "secret-token Bearer another-token", (), None
    )
    text = formatter.format(record)
    assert "secret-token" not in text
    assert "another-token" not in text


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
async def client(paths):
    settings = Settings(max_request_bytes=1024)
    stop = Mock()
    app = build_http_app(paths, settings, "test-token", stop)
    async with app.app.router.lifespan_context(app.app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765"
        ) as connection:
            yield connection, stop


@pytest.mark.anyio
async def test_health_and_mcp_are_public_but_control_requires_auth(client):
    connection, stop = client
    assert (await connection.get("/health")).status_code == 200
    assert (await connection.post("/mcp")).status_code != 401
    for path in ("/authorize", "/register", "/.well-known/oauth-authorization-server"):
        assert (await connection.get(path)).status_code == 401
    for route in ("/status", "/control/stop"):
        assert (await connection.post(route)).status_code == 401
    response = await connection.get("/status", headers={"Authorization": "Bearer wrong"})
    assert response.status_code == 401
    stop.assert_not_called()


@pytest.mark.anyio
async def test_http_rejects_origin_and_host_and_large_stream(client):
    connection, _ = client
    response = await connection.get("/health", headers={"Origin": "https://example.org"})
    assert response.status_code == 403
    assert (await connection.get("/health", headers={"Host": "example.org"})).status_code == 403
    response = await connection.post(
        "/mcp", headers={"Authorization": "Bearer test-token"}, content=b"x" * 1025
    )
    assert response.status_code == 413


@pytest.mark.anyio
async def test_stop_checks_instance_and_requests_graceful_shutdown(client):
    connection, stop = client
    headers = {"Authorization": "Bearer test-token"}
    assert (await connection.post("/control/stop", headers=headers)).status_code == 409
    identity = (await connection.get("/health")).json()["instance_id"]
    headers["X-SpriteForge-Instance"] = identity
    assert (await connection.post("/control/stop", headers=headers)).status_code == 200
    stop.assert_called_once()


def test_metadata_only_release_does_not_touch_files_or_stop_daemon(paths):
    before = set(paths.root.rglob("*"))
    info = classify_release({"tag_name": "0.0.1", "assets": [], "body": "Test release"})
    assert info.classification == "metadata_only"
    assert not info.download_available and not info.apply_available
    assert "does not contain an installable package" in info.message
    assert set(paths.root.rglob("*")) == before


def test_source_archives_are_not_installable():
    info = classify_release(
        {"tag_name": "0.0.1", "assets": [], "zipball_url": "https://api.github.com/source.zip"}
    )
    assert info.package_name is None


@pytest.mark.parametrize("trusted", [True, False])
def test_release_requires_official_package_and_manifest(trusted):
    prefix = "https://github.com/katsushoe/SpriteForge/releases/download/0.0.2/"
    if not trusted:
        prefix = "https://malicious.example/"
    name = "SpriteForge-0.0.2-windows-x64.msi"
    info = classify_release(
        {
            "tag_name": "0.0.2",
            "assets": [
                {"name": name, "browser_download_url": prefix + name},
                {"name": "SHA256SUMS.txt", "browser_download_url": prefix + "SHA256SUMS.txt"},
            ],
        },
        current="0.0.1",
    )
    assert info.classification == ("package_available" if trusted else "metadata_only")
    assert info.download_available is trusted
    assert not info.apply_available


def test_tray_exit_leaves_daemon_running(paths, monkeypatch):
    controller = TrayController(paths, Settings())
    lifecycle = Mock()
    monkeypatch.setattr(controller, "lifecycle", lifecycle)
    try:
        controller.exit()
        lifecycle.assert_not_called()
        assert controller.closed.is_set()
    finally:
        controller.executor.shutdown()


def test_tray_explicit_exit_and_stop_uses_lifecycle(paths, monkeypatch):
    controller = TrayController(paths, Settings())
    lifecycle = Mock()
    monkeypatch.setattr(controller, "lifecycle", lifecycle)
    try:
        controller.exit(True)
        lifecycle.assert_called_once_with("stop")
    finally:
        controller.executor.shutdown()


def test_tray_update_actions_are_in_submenu(paths):
    controller = TrayController(paths, Settings(), language="en")
    try:
        items = list(controller.menu().items)
        update = next(item for item in items if item.text == "Updates")
        assert {item.text for item in update.submenu.items} >= {
            "Check for updates",
            "Download update",
            "Install and restart",
        }
        assert not any(item.text == "Download update" for item in items)
    finally:
        controller.executor.shutdown()


def labels(menu):
    from pystray import Menu

    return [item.text for item in menu.items if item is not Menu.SEPARATOR]


@pytest.mark.parametrize(
    ("language", "server", "expected"),
    [
        ("en", "MCP server", ["Check status", "Start", "Stop", "Restart"]),
        ("ja", "MCPサーバー", ["状態を確認", "起動", "停止", "再起動"]),
    ],
)
def test_tray_server_submenu_follows_shared_layout(paths, language, server, expected):
    controller = TrayController(paths, Settings(), language=language)
    try:
        top = list(controller.menu().items)
        assert top[0].text == server
        submenu = labels(top[0].submenu)
        assert submenu[1:] == expected
        assert submenu[0] == controller.state_text()
        assert labels(controller.menu())[-2:] == [controller.t("exit"), controller.t("exit_stop")]
    finally:
        controller.executor.shutdown()


def test_tray_server_submenu_shows_running_details_and_enables_stop(paths):
    controller = TrayController(paths, Settings(), language="en")
    controller.status = {"state": "running", "pid": 42, "endpoint": "http://127.0.0.1:1/mcp"}
    try:
        items = {item.text: item for item in controller.server_menu().items if item.text}
        assert "Status: running" in items and "PID: 42" in items
        assert items["Stop"].enabled and items["Restart"].enabled
        assert not items["Start"].enabled
    finally:
        controller.executor.shutdown()


@pytest.mark.parametrize(("answer", "calls"), [(False, 0), (True, 1)])
def test_tray_stop_asks_before_disconnecting_clients(paths, monkeypatch, answer, calls):
    controller = TrayController(paths, Settings(), language="en")
    controller.status = {"state": "running"}
    asked = []
    monkeypatch.setattr(controller, "confirm", lambda key: asked.append(key) or answer)
    lifecycle = Mock()
    monkeypatch.setattr(controller, "lifecycle", lifecycle)
    try:
        controller.request("stop")
        controller.executor.shutdown(wait=True)
        assert asked == ["confirm_stop"]
        assert lifecycle.call_count == calls
    finally:
        controller.executor.shutdown()


@pytest.mark.parametrize("menu_entry", ["request", "request_exit_and_stop"])
def test_tray_asks_outside_the_icon_thread(paths, monkeypatch, menu_entry):
    # On the icon's thread pystray's window keeps the activation and the buttons stay dead.
    controller = TrayController(paths, Settings(), language="en")
    controller.status = {"state": "running"}
    threads = []
    monkeypatch.setattr(
        controller, "confirm", lambda key: threads.append(threading.current_thread())
    )
    arguments = ["restart"] if menu_entry == "request" else []
    getattr(controller, menu_entry)(*arguments)
    controller.executor.shutdown(wait=True)
    assert len(threads) == 1 and threads[0] is not threading.current_thread()
    assert not controller.busy and not controller.closed.is_set()


def test_tray_start_does_not_ask(paths, monkeypatch):
    controller = TrayController(paths, Settings(), language="en")
    monkeypatch.setattr(controller, "confirm", Mock(side_effect=AssertionError("asked")))
    lifecycle = Mock()
    monkeypatch.setattr(controller, "lifecycle", lifecycle)
    controller.request("start")
    controller.executor.shutdown(wait=True)
    lifecycle.assert_called_once_with("start")


@pytest.mark.parametrize(
    ("flags", "answer"),
    [
        (tray.MB_YESNO | tray.MB_ICONWARNING, tray.IDNO),
        (tray.MB_OK | tray.MB_ICONWARNING, tray.IDOK),
    ],
)
def test_tray_exit_answers_an_open_dialog(flags, answer):
    # A dialog left open used to block the tray's worker, so `tray-exit` timed out.
    dialogs = tray.DialogRegistry()
    results = []
    # Daemon thread: a dialog that stayed open must not keep the test process alive.
    worker = threading.Thread(
        target=lambda: results.append(dialogs.show("test", flags)), daemon=True
    )
    worker.start()
    try:
        while not dialogs.open and worker.is_alive():
            threading.Event().wait(0.05)
        assert dialogs.dismiss(timeout=10)
        worker.join(10)
        assert not worker.is_alive()
        assert results == [answer]
        # Once the tray is closing, no new dialog appears and the safe answer is returned.
        assert dialogs.show("later", flags) == answer and not dialogs.open
    finally:
        dialogs.dismiss(timeout=1)
        worker.join(1)


@pytest.mark.parametrize(
    ("status", "lamp"),
    [
        (None, None),
        ({"state": "running"}, "running"),
        ({"state": "starting"}, "transitioning"),
        ({"state": "stopping"}, "transitioning"),
        ({"state": "stopped"}, "stopped"),
        ({"state": "error"}, "error"),
        ({}, "error"),
    ],
)
def test_tray_lamp_follows_server_state(status, lamp):
    assert tray.lamp_state(status) == lamp


def test_tray_icon_draws_the_lamp_at_the_bottom_right():
    plain = tray.create_image()
    for lamp, color in tray.LAMP_COLORS.items():
        image = tray.create_image(lamp)
        assert image.size == plain.size == (64, 64)
        # Lamp centre in the state colour, its rim white, the top left untouched.
        assert image.getpixel((48, 48)) == (*color, 255)
        assert image.getpixel((48, 33)) == (255, 255, 255, 255)
        assert image.getpixel((8, 8)) == plain.getpixel((8, 8))
    assert plain.getpixel((48, 48)) != (*tray.LAMP_COLORS["running"], 255)


def test_tray_refresh_runs_on_the_icon_thread_once_its_window_exists(paths, monkeypatch):
    # Icon changes from the polling thread were not redrawn until the menu was opened.
    controller = TrayController(paths, Settings(), language="en")
    posted = []
    monkeypatch.setattr(tray, "post_message", lambda hwnd, message: posted.append((hwnd, message)))
    applied = Mock()
    monkeypatch.setattr(controller, "apply_refresh", applied)
    try:
        controller.icon = SimpleNamespace(_hwnd=None)
        controller.refresh_on_icon_thread = True
        controller.refresh()  # no window yet: applied directly
        controller.icon._hwnd = 1234
        controller.refresh()
        controller.refresh_on_icon_thread = False
        controller.refresh()  # backend without the message table: applied directly
        assert posted == [(1234, tray.WM_APP_REFRESH)]
        assert applied.call_count == 2
    finally:
        controller.executor.shutdown()


def test_tray_changes_the_icon_only_when_the_lamp_changes(paths):
    controller = TrayController(paths, Settings(), language="en")
    images = []

    class Icon:
        title = ""

        def update_menu(self):
            pass

        @property
        def icon(self):
            return images[-1] if images else None

        @icon.setter
        def icon(self, image):
            images.append(image)

    controller.icon = Icon()
    try:
        for state in ["running", "running", "stopping", "stopped", "stopped", "running"]:
            controller.status = {"state": state}
            controller.refresh()
        # Same lamp, same image: pystray rebuilds the tray icon on every assignment.
        assert len(images) == 4
        assert images[0] is images[3]
        assert controller.icon.title == f"SpriteForge MCP - {controller.state_text()}"
    finally:
        controller.executor.shutdown()


def test_daemon_uses_windowless_interpreter(tmp_path, monkeypatch):
    console = tmp_path / "python.exe"
    console.write_bytes(b"")
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setattr(sys, "executable", str(console))
    with pytest.raises(FileNotFoundError):
        runtime.windowless_interpreter()
    (tmp_path / "pythonw.exe").write_bytes(b"")
    assert runtime.windowless_interpreter() == tmp_path / "pythonw.exe"


def test_identity_accepts_only_the_console_windowless_pair(tmp_path):
    own = tmp_path / "python.exe"
    assert identity.same_interpreter(tmp_path / "pythonw.exe", own)
    assert identity.same_interpreter(tmp_path / "python.exe", own)
    assert not identity.same_interpreter(tmp_path / "other" / "pythonw.exe", own)
    assert not identity.same_interpreter(tmp_path / "evil.exe", own)


def test_shared_registry_excludes_lifecycle():
    async def inspect():
        tools = await build_mcp_server().list_tools()
        assert [tool.name for tool in tools] == ["get_version"]
        assert tools[0].annotations.readOnlyHint is True

    asyncio.run(inspect())


def test_stdio_is_protocol_only_and_does_not_start_http(paths):
    async def connect():
        parameters = StdioServerParameters(
            command=sys.executable,
            args=[
                "-m",
                "spriteforge_mcp",
                "--data-root",
                str(paths.root),
                "stdio",
            ],
        )
        async with stdio_client(parameters) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                result = await session.call_tool("get_version", {})
                assert [tool.name for tool in tools.tools] == [
                    "get_version", "create_project", "list_projects", "get_project",
                    "load_sprite", "list_assets", "analyze_sprite",
                    "get_job", "list_jobs", "cancel_job", "retry_job", "generate_sprite",
                    "export_spritesheet", "export_gif", "inspect_frames",
                ]
                assert result.structuredContent["name"] == "SpriteForge MCP"
        assert not paths.metadata.exists()

    asyncio.run(connect())


def test_background_lifecycle_two_clients_restart_and_stale_pid(paths):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    paths.settings_file.write_text(f"port = {port}\nstartup_timeout = 120\n", encoding="utf-8")
    settings = paths.settings()
    manager = Manager(paths, settings)
    paths.metadata.write_text(json.dumps({"pid": 1, "instance_id": "stale"}), encoding="utf-8")
    started = manager.start()
    try:
        assert started["state"] == "running"
        assert manager.start()["pid"] == started["pid"]
        token = local_token(paths)
        status = httpx.get(
            f"http://127.0.0.1:{port}/status",
            headers={"Authorization": f"Bearer {token}"},
            timeout=30,
            trust_env=False,
        ).json()
        assert status["jobs_available"] is True
        assert (status["active_jobs"], status["queued_jobs"]) == (0, 0)

        async def one_client():
            async with httpx.AsyncClient(
                headers={"Authorization": f"Bearer {token}"},
                timeout=httpx.Timeout(30, connect=5),
                trust_env=False,
            ) as http_client:
                async with streamable_http_client(
                    f"http://127.0.0.1:{port}/mcp",
                    http_client=http_client,
                ) as (read, write, _):
                    async with ClientSession(read, write) as session:
                        await session.initialize()
                        assert (await session.list_tools()).tools[0].name == "get_version"
                        result = await session.call_tool("get_version", {})
                        assert result.structuredContent["version"] == __version__
                        bad = await session.call_tool("missing_tool", {})
                        assert bad.isError

        async def two_clients():
            await asyncio.gather(one_client(), one_client())

        asyncio.run(two_clients())
        # A separate CLI invocation does not own the already-running daemon.
        command = subprocess.run(
            [
                sys.executable,
                "-m",
                "spriteforge_mcp",
                "--data-root",
                str(paths.root),
                "status",
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        assert command.returncode == 0, command.stderr
        assert json.loads(command.stdout)["pid"] == started["pid"]
        restarted = manager.restart()
        assert restarted["instance_id"] != started["instance_id"]
        assert not httpx.get(f"http://127.0.0.1:{port}/status", trust_env=False).is_success
    finally:
        manager.stop()
    assert manager.status()["state"] == "stopped"
    assert not paths.metadata.exists()
