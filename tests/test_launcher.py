import sys
from pathlib import Path

import pytest

from spriteforge_mcp import autostart, identity, launcher, tray_signal
from spriteforge_mcp.cli import main


@pytest.fixture
def installed(monkeypatch, tmp_path):
    """Pretend to run as the frozen spriteforge.exe of an MSI installation."""
    folder = tmp_path / "SpriteForgeMCP"
    folder.mkdir()
    for name in launcher.FROZEN_PROGRAMS:
        (folder / name).write_bytes(b"")
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(folder / launcher.CONSOLE_PROGRAM))
    return folder


def test_development_runs_the_module_with_pythonw(monkeypatch, tmp_path):
    monkeypatch.delattr(sys, "frozen", raising=False)
    (tmp_path / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(sys, "executable", str(tmp_path / "python.exe"))
    assert launcher.module_arguments() == ["-m", "spriteforge_mcp"]
    assert launcher.windowless_executable() == tmp_path / "pythonw.exe"
    assert launcher.cli_command() == [str(tmp_path / "python.exe"), "-m", "spriteforge_mcp"]
    assert launcher.known_program(Path("pythonw.exe"))
    assert not launcher.known_program(Path("spriteforgew.exe"))


def test_installation_runs_its_own_programs(installed):
    assert launcher.module_arguments() == []
    assert launcher.windowless_executable() == installed.resolve() / "spriteforgew.exe"
    assert launcher.cli_command() == [str(installed.resolve() / "spriteforge.exe")]
    assert launcher.known_program(Path("SpriteForgeW.exe"))
    assert not launcher.known_program(Path("python.exe"))


def test_installed_daemon_must_come_from_the_same_folder(installed, tmp_path):
    own = installed / "spriteforge-tray.exe"
    assert identity.same_interpreter(installed / "spriteforgew.exe", own)
    other = tmp_path / "other"
    other.mkdir()
    (other / "spriteforgew.exe").write_bytes(b"")
    assert not identity.same_interpreter(other / "spriteforgew.exe", own)
    assert not identity.same_interpreter(installed / "python.exe", own)


def test_missing_windowless_program_is_reported(installed):
    (installed / "spriteforgew.exe").unlink()
    with pytest.raises(FileNotFoundError, match="spriteforgew.exe"):
        launcher.windowless_executable()


@pytest.mark.parametrize(
    ("value", "removed"),
    [
        ('"{own}" --start-server', True),
        ('"{other}" --start-server', False),
        ("spriteforge-tray.exe --start-server", False),
    ],
)
def test_uninstall_removes_only_its_own_logon_entry(
    installed, monkeypatch, tmp_path, value, removed
):
    other = tmp_path / "dev" / "spriteforge-tray.exe"
    entry = value.format(own=installed / "spriteforge-tray.exe", other=other)
    deleted = []
    monkeypatch.setattr(autostart, "current", lambda: None if deleted else entry)

    class Key:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(autostart.winreg, "OpenKey", lambda *args: Key())
    monkeypatch.setattr(autostart.winreg, "DeleteValue", lambda key, name: deleted.append(name))
    result = autostart.disable(only_this_installation=True)
    assert deleted == ([autostart.VALUE_NAME] if removed else [])
    assert result["autostart"] is (not removed)


@pytest.mark.parametrize(("state", "code"), [("exited", 0), ("not_running", 0), ("timeout", 1)])
def test_cli_tray_exit(monkeypatch, tmp_path, capsys, state, code):
    monkeypatch.setattr(tray_signal, "request_exit", lambda: {"state": state})
    assert main(["--data-root", str(tmp_path), "tray-exit"]) == code
    assert f'"state": "{state}"' in capsys.readouterr().out


def test_request_exit_without_a_tray(monkeypatch):
    monkeypatch.setattr(tray_signal, "tray_running", lambda: False)
    assert tray_signal.request_exit() == {"state": "not_running"}


def test_exit_listener_receives_a_request(monkeypatch):
    # A private event name keeps a real running tray out of this test.
    monkeypatch.setattr(tray_signal, "event_name", lambda: r"Local\SpriteForgeMCPTest-TrayExit")
    monkeypatch.setattr(tray_signal, "tray_running", lambda: True)
    listener = tray_signal.ExitListener()
    try:
        assert not listener.wait(0)
        monkeypatch.setattr(tray_signal.time, "monotonic", iter([0, 100]).__next__)
        assert tray_signal.request_exit(timeout=1)["state"] == "timeout"
        assert listener.wait(0)
    finally:
        listener.close()
