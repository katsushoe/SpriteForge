import json
import winreg
from unittest.mock import Mock

import pytest

from spriteforge_mcp import autostart, tray
from spriteforge_mcp.cli import main
from spriteforge_mcp.config import Paths, Settings

TEST_KEY = r"Software\SpriteForgeMCPTest\Run"


@pytest.fixture
def run_key(monkeypatch, tmp_path):
    """Redirect to a throwaway HKCU key so the user's real Run key is never touched."""
    monkeypatch.setattr(autostart, "RUN_KEY", TEST_KEY)
    executable = tmp_path / "Scripts" / "spriteforge-tray.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"")
    monkeypatch.setattr(autostart.sys, "executable", str(executable.with_name("pythonw.exe")))
    yield executable
    for path in (TEST_KEY, r"Software\SpriteForgeMCPTest"):
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, path)
        except FileNotFoundError:
            pass


def test_enable_disable_round_trip_is_idempotent(run_key, tmp_path):
    root = tmp_path / "data"
    assert autostart.status() == {"autostart": False, "command": None}
    first = autostart.enable(root)
    assert autostart.enable(root) == first
    assert first["autostart"]
    assert first["command"] == (
        f'"{run_key.resolve()}" --start-server --data-root "{root.resolve()}"'
    )
    assert autostart.disable() == {"autostart": False, "command": None}
    assert autostart.disable() == {"autostart": False, "command": None}


def test_default_data_root_is_not_written(run_key, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    command = autostart.command(tmp_path / "SpriteForgeMCP")
    assert command == f'"{run_key.resolve()}" --start-server'


def test_missing_tray_executable_fails_without_writing(monkeypatch, tmp_path):
    monkeypatch.setattr(autostart, "RUN_KEY", TEST_KEY)
    monkeypatch.setattr(autostart.sys, "executable", str(tmp_path / "pythonw.exe"))
    monkeypatch.setattr(autostart.shutil, "which", lambda name: None)
    with pytest.raises(FileNotFoundError):
        autostart.enable(tmp_path)
    assert not autostart.is_enabled()


def test_cli_autostart_commands(run_key, tmp_path, capsys):
    root = str(tmp_path / "data")
    assert main(["--data-root", root, "autostart", "enable"]) == 0
    assert json.loads(capsys.readouterr().out)["autostart"]
    assert main(["--data-root", root, "autostart", "status"]) == 0
    assert json.loads(capsys.readouterr().out)["autostart"]
    assert main(["--data-root", root, "autostart", "disable"]) == 0
    assert not json.loads(capsys.readouterr().out)["autostart"]


def test_tray_toggle_switches_the_run_value(run_key, tmp_path):
    controller = tray.TrayController(Paths(tmp_path / "data"), Settings(), language="ja")
    controller.toggle_autostart()
    assert autostart.is_enabled()
    controller.toggle_autostart()
    assert not autostart.is_enabled()


def test_tray_menu_shows_checked_autostart_item(run_key, tmp_path):
    controller = tray.TrayController(Paths(tmp_path / "data"), Settings(), language="ja")
    item = next(i for i in controller.menu().items if i.text == "Windowsログオン時に起動")
    assert not item.checked
    autostart.enable(controller.paths.root)
    assert item.checked


@pytest.mark.parametrize("state, calls", [("stopped", 1), ("running", 0)])
def test_logon_start_only_starts_a_stopped_server(monkeypatch, tmp_path, state, calls):
    controller = tray.TrayController(Paths(tmp_path / "data"), Settings(), language="en")
    monkeypatch.setattr(tray.Manager, "status", lambda self: {"state": state})
    lifecycle = Mock()
    monkeypatch.setattr(controller, "lifecycle", lifecycle)
    controller.start_if_stopped()
    assert lifecycle.call_count == calls


def test_tray_entry_passes_start_flag(monkeypatch, tmp_path):
    run = Mock()
    monkeypatch.setattr(tray, "run_tray", run)
    assert tray.main(["--data-root", str(tmp_path), "--start-server"]) == 0
    assert run.call_args.kwargs["start_server"] is True
    assert tray.main(["--data-root", str(tmp_path)]) == 0
    assert run.call_args.kwargs["start_server"] is False
