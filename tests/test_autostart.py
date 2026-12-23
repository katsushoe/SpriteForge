import json
import subprocess
import winreg
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock

import pytest

from spriteforge_mcp import autostart, tray
from spriteforge_mcp.cli import main
from spriteforge_mcp.config import Paths, Settings

TEST_KEY = r"Software\SpriteForgeMCPTest\Run"
APPROVED_KEY = r"Software\SpriteForgeMCPTest\Approved"


@pytest.fixture
def run_key(monkeypatch, tmp_path):
    """Throwaway HKCU keys; the task name is unique to this run (TEST_NAMESPACE_ENV)."""
    assert "_Test" in autostart.task_name()
    monkeypatch.setattr(autostart, "RUN_KEY", TEST_KEY)
    monkeypatch.setattr(autostart, "APPROVED_KEY", APPROVED_KEY)
    executable = tmp_path / "Scripts" / "spriteforge-tray.exe"
    executable.parent.mkdir()
    executable.write_bytes(b"")
    monkeypatch.setattr(autostart.sys, "executable", str(executable.with_name("pythonw.exe")))
    yield executable
    autostart._delete_task()
    for path in (TEST_KEY, APPROVED_KEY, r"Software\SpriteForgeMCPTest"):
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
        f'"{run_key.resolve()}" --start-server --data-root {root.resolve()}'
    )
    assert autostart.disable() == {"autostart": False, "command": None}
    assert autostart.disable() == {"autostart": False, "command": None}


def test_default_data_root_is_not_written(run_key, monkeypatch, tmp_path):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    command = autostart.enable(tmp_path / "SpriteForgeMCP")["command"]
    assert command == f'"{run_key.resolve()}" --start-server'


def test_task_runs_at_logon_of_this_user_without_elevation_or_limits(run_key, tmp_path):
    autostart.enable(tmp_path / "データ & <1>")
    with autostart._task_folder() as folder:
        definition = autostart._find(folder).Definition
        trigger, principal, limits = (
            definition.Triggers.Item(1), definition.Principal, definition.Settings
        )
        assert definition.Triggers.Count == 1 and trigger.Type == 9  # TASK_TRIGGER_LOGON
        assert trigger.UserId  # not "any user", which would need an administrator
        assert principal.LogonType == 3 and principal.RunLevel == 0
        assert limits.ExecutionTimeLimit == "PT0S" and limits.Priority == 4
        assert not limits.DisallowStartIfOnBatteries and not limits.StopIfGoingOnBatteries
        assert "データ & <1>" in definition.Actions.Item(1).Arguments


def set_legacy(command, approved=None):
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, TEST_KEY) as key:
        winreg.SetValueEx(key, autostart.VALUE_NAME, 0, winreg.REG_SZ, command)
    if approved is not None:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, APPROVED_KEY) as key:
            winreg.SetValueEx(key, autostart.VALUE_NAME, 0, winreg.REG_BINARY, approved)


def test_run_value_of_older_versions_becomes_the_task(run_key):
    command = '"C:\\Other place\\spriteforge-tray.exe" --start-server --data-root "D:\\a b"'
    set_legacy(command, approved=b"\x02" + bytes(11))
    assert autostart.status() == {"autostart": True, "command": command}
    assert autostart.migrate()
    assert autostart._legacy() is None and autostart._task() is not None
    assert autostart.status() == {"autostart": True, "command": command}
    assert not autostart.migrate()


def test_run_value_turned_off_in_task_manager_stays_off(run_key):
    set_legacy('"C:\\x\\spriteforge-tray.exe" --start-server', approved=b"\x03" + bytes(11))
    assert not autostart.is_enabled()
    assert autostart.migrate()
    assert autostart._legacy() is None and not autostart.is_enabled()


def test_enable_and_disable_replace_an_older_run_value(run_key, tmp_path):
    set_legacy('"C:\\x\\spriteforge-tray.exe" --start-server')
    autostart.enable(tmp_path)
    assert autostart._legacy() is None
    set_legacy('"C:\\x\\spriteforge-tray.exe" --start-server')
    assert not autostart.disable()["autostart"]


def test_task_disabled_in_task_scheduler_counts_as_off_and_is_removed(run_key, tmp_path):
    autostart.enable(tmp_path)
    subprocess.run(
        ["schtasks", "/Change", "/TN", autostart.task_name(), "/DISABLE"],
        check=True, capture_output=True,
    )
    assert not autostart.is_enabled()
    autostart.disable(only_this_installation=True)
    assert autostart._task(include_disabled=True) is None


def test_uninstall_leaves_the_task_of_another_copy(run_key, tmp_path, monkeypatch):
    autostart.enable(tmp_path)
    monkeypatch.setattr(autostart.sys, "executable", str(tmp_path / "other" / "spriteforgew.exe"))
    assert autostart.disable(only_this_installation=True)["autostart"]


def test_status_works_from_several_threads(run_key, tmp_path):
    # The tray reads the state on its icon thread and changes it on a worker thread.
    autostart.enable(tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        assert all(pool.map(lambda _: autostart.is_enabled(), range(40)))


def test_menu_opens_when_task_scheduler_does_not_answer(run_key, monkeypatch):
    def fail(**_):
        raise autostart.AutostartError("unavailable")

    monkeypatch.setattr(autostart, "_task", fail)
    assert not autostart.is_enabled()


def test_missing_tray_executable_fails_without_writing(run_key, monkeypatch, tmp_path):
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


def test_tray_toggle_switches_the_logon_start(run_key, tmp_path):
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
