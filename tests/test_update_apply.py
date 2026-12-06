import hashlib
import json
import subprocess

import pytest

from spriteforge_mcp import update_apply, updater
from spriteforge_mcp.config import Paths, Settings, write_json

VERSION = "9.9.9"
PACKAGE = b"MSI package bytes"


@pytest.fixture
def paths(tmp_path):
    return Paths(tmp_path / "data dir")


def stage(paths, data=PACKAGE, version=VERSION):
    folder = updater.updates_dir(paths)
    folder.mkdir(parents=True, exist_ok=True)
    name = updater.package_name(version)
    (folder / name).write_bytes(data)
    write_json(
        updater.staged_record(paths),
        {
            "version": version,
            "package": name,
            "sha256": hashlib.sha256(data).hexdigest(),
            "size": len(data),
            "staged_at": 0,
        },
    )
    return folder / name


@pytest.fixture
def launched(monkeypatch):
    commands = []
    monkeypatch.setattr(update_apply, "launch", commands.append)
    monkeypatch.setattr(update_apply, "tray_running", lambda: False)
    return commands


def stop_result(monkeypatch, state="stopped"):
    from spriteforge_mcp import runtime

    calls = []

    def stop(self):
        calls.append(self)
        return {"state": state}

    monkeypatch.setattr(runtime.Manager, "stop", stop)
    return calls


def test_apply_requires_a_staged_package(paths, launched, monkeypatch):
    stops = stop_result(monkeypatch)
    with pytest.raises(update_apply.ApplyError, match="update download"):
        update_apply.apply_update(paths, Settings(), wait_pid=1)
    assert not stops and not launched


def test_apply_refuses_a_changed_package(paths, launched, monkeypatch):
    stops = stop_result(monkeypatch)
    stage(paths).write_bytes(b"tampered")
    with pytest.raises(update_apply.ApplyError, match="changed"):
        update_apply.apply_update(paths, Settings(), wait_pid=1)
    assert not stops and not launched


def test_cli_apply_refuses_when_the_tray_does_not_exit(paths, launched, monkeypatch):
    stops = stop_result(monkeypatch)
    monkeypatch.setattr(update_apply, "tray_running", lambda: True)
    monkeypatch.setattr(update_apply, "request_exit", lambda: {"state": "timeout"})
    stage(paths)
    with pytest.raises(update_apply.ApplyError, match="tray"):
        update_apply.apply_update(paths, Settings(), wait_pid=1)
    assert not stops and not launched


def test_cli_apply_asks_the_tray_to_exit_first(paths, launched, monkeypatch):
    stops = stop_result(monkeypatch)
    requests = []
    monkeypatch.setattr(update_apply, "tray_running", lambda: True)
    monkeypatch.setattr(
        update_apply, "request_exit", lambda: requests.append(1) or {"state": "exited"}
    )
    stage(paths)
    result = update_apply.apply_update(paths, Settings(), wait_pid=1)
    assert result["state"] == "installing"
    assert requests == [1] and len(stops) == 1 and len(launched) == 1


def test_apply_needs_the_server_stopped(paths, launched, monkeypatch):
    stop_result(monkeypatch, state="running")
    stage(paths)
    with pytest.raises(update_apply.ApplyError, match="did not stop"):
        update_apply.apply_update(paths, Settings(), wait_pid=1)
    assert not launched


def test_apply_stops_the_server_and_hands_over_to_the_helper(paths, launched, monkeypatch):
    stops = stop_result(monkeypatch)
    package = stage(paths)
    result = update_apply.apply_update(paths, Settings(), wait_pid=4321, from_tray=True)
    assert result["state"] == "installing" and result["version"] == VERSION
    assert len(stops) == 1
    [command] = launched
    helper = updater.updates_dir(paths) / update_apply.HELPER_NAME
    assert helper.read_bytes().startswith(b"\xef\xbb\xbf")
    assert command[command.index("-File") + 1] == str(helper)
    assert command[command.index("-Msi") + 1] == str(package)
    assert command[command.index("-Sha256") + 1] == hashlib.sha256(PACKAGE).hexdigest()
    assert command[command.index("-Installer") + 1].lower().endswith(r"system32\msiexec.exe")
    assert command[command.index("-WaitPid") + 1] == "4321"
    assert command[command.index("-DataRoot") + 1] == str(paths.root.resolve())


def test_staged_status_offers_apply(paths):
    stage(paths)
    status = updater.staged_status(paths)
    assert status["state"] == "staged" and status["apply_available"] is True


# --- the PowerShell helper itself, with a stand-in for msiexec ------------------------


def run_helper(paths, package, code, sha=None):
    folder = updater.updates_dir(paths)
    helper = folder / update_apply.HELPER_NAME
    helper.write_bytes(update_apply.HELPER.encode("utf-8-sig"))
    calls = folder / "installer-args.txt"
    installer = folder / "fake msiexec.cmd"
    installer.write_text(f'@echo %* > "{calls}"\r\n@exit /b {code}\r\n', encoding="ascii")
    result = folder / update_apply.RESULT_NAME
    subprocess.run(
        [
            str(update_apply.powershell()),
            "-NoProfile",
            "-NonInteractive",
            "-ExecutionPolicy",
            "Bypass",
            "-File",
            str(helper),
            "-Msi",
            str(package),
            "-Sha256",
            sha or hashlib.sha256(PACKAGE).hexdigest(),
            "-Version",
            VERSION,
            "-Result",
            str(result),
            "-Log",
            str(folder / update_apply.LOG_NAME),
            "-Installer",
            str(installer),
            "-Record",
            str(updater.staged_record(paths)),
        ],
        check=True,
        timeout=60,
    )
    invoked = calls.read_text(encoding="mbcs").strip() if calls.exists() else None
    return json.loads(result.read_text(encoding="utf-8")), invoked


def test_helper_installs_and_removes_the_staged_package(paths):
    package = stage(paths)
    result, invoked = run_helper(paths, package, 0)
    assert result["state"] == "installed" and result["exit_code"] == 0
    assert invoked.startswith(f'/i "{package}" /passive /norestart /l*v')
    # The helper starts the tray itself, so the MSI must not start a second one.
    assert invoked.endswith("SPRITEFORGE_NO_START=1")
    assert not package.exists() and not updater.staged_record(paths).exists()
    assert update_apply.last_result(paths)["state"] == "installed"


def test_helper_keeps_the_package_when_the_installer_fails(paths):
    package = stage(paths)
    result, _ = run_helper(paths, package, 1603)
    assert result["state"] == "failed" and result["exit_code"] == 1603
    assert package.exists()


def test_helper_rechecks_the_hash_before_installing(paths):
    package = stage(paths)
    result, invoked = run_helper(paths, package, 0, sha="0" * 64)
    assert result["state"] == "verification_failed"
    assert invoked is None and package.exists()


# --- tray ---------------------------------------------------------------------------


def tray(paths, monkeypatch, **settings):
    from spriteforge_mcp import tray as tray_module

    controller = tray_module.TrayController(paths, Settings(**settings), language="en")
    monkeypatch.setattr(
        tray_module,
        "check_updates",
        lambda prereleases=False: {
            "state": "checked",
            "version": VERSION,
            "message": "available",
            "download_available": True,
        },
    )
    notes = []
    monkeypatch.setattr(controller, "notify", notes.append)
    return tray_module, controller, notes


def test_tray_announces_a_new_version_once(paths, monkeypatch):
    _, controller, notes = tray(paths, monkeypatch)
    controller.check_update(announce=True)
    controller.check_update(announce=True)
    assert notes == [f"SpriteForge {VERSION} is available. Open Updates in the tray menu to "
                     "download it."]
    controller.executor.shutdown()


def test_tray_offers_install_for_a_staged_package(paths, monkeypatch):
    _, controller, _ = tray(paths, monkeypatch)
    stage(paths)
    controller.check_update()
    assert controller.update["apply_available"] is True
    assert controller.update["download_available"] is False
    item = next(i for i in controller.updates_menu().items if i.text == "Install and restart")
    assert item.enabled
    controller.executor.shutdown()


@pytest.mark.parametrize("answer", [True, False])
def test_tray_install_asks_then_hands_over_and_exits(paths, monkeypatch, answer):
    tray_module, controller, _ = tray(paths, monkeypatch)
    stage(paths)
    calls = []
    monkeypatch.setattr(controller, "confirm_text", lambda text: answer)
    monkeypatch.setattr(
        tray_module, "apply_update", lambda *args, **kwargs: calls.append(kwargs) or {}
    )
    controller.install()
    assert len(calls) == (1 if answer else 0)
    assert controller.closed.is_set() is answer
    if answer:
        assert calls[0]["from_tray"] is True
    controller.executor.shutdown()


def test_periodic_check_can_be_turned_off(paths, monkeypatch):
    _, controller, _ = tray(paths, monkeypatch, update_check_hours=0)
    controller.periodic_check()  # returns at once instead of looping
    controller.executor.shutdown()


def test_tray_reports_a_failed_install_once(paths, monkeypatch):
    tray_module, controller, _ = tray(paths, monkeypatch)
    shown = []
    monkeypatch.setattr(tray_module, "message_box", lambda text, flags: shown.append(text))
    folder = updater.updates_dir(paths)
    folder.mkdir(parents=True)
    write_json(
        folder / update_apply.RESULT_NAME,
        {"state": "failed", "version": VERSION, "exit_code": 1603, "log": "x.log"},
    )
    controller.report_last_apply()
    controller.report_last_apply()
    assert len(shown) == 1 and "1603" in shown[0]
    controller.executor.shutdown()
