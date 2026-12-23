"""Per-user logon start: a Task Scheduler task launches the tray, which starts the daemon.

The task runs at the current user's logon, only for that user and without elevation. It does not
depend on Explorer, unlike the HKCU Run value used up to 0.1.0.0: Windows skips Run entries when
Explorer fails while signing in. `migrate` turns such a value into the task. The installer
registers the task through `spriteforge autostart enable|disable`, and the tray menu toggles it.
"""

import shutil
import subprocess
import sys
import threading
import winreg
from contextlib import contextmanager
from pathlib import Path
from xml.sax.saxutils import escape

from spriteforge_mcp.locations import default_root
from spriteforge_mcp.security import mutex_name

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
# Task Manager's "Startup apps" page records here that the user turned a Run value off.
APPROVED_KEY = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved\Run"
VALUE_NAME = "SpriteForgeMCP"
TRAY_PROGRAM = "spriteforge-tray"
START_FLAG = "--start-server"

TASK_CREATE_OR_UPDATE = 6
TASK_LOGON_INTERACTIVE_TOKEN = 3
TASK_ACTION_EXEC = 0
NOT_FOUND = {0x80070002, 0x80070003}
_com = threading.local()
# No time limit, also on battery, and normal priority (the scheduler's default is below normal,
# which the server would inherit).
TASK_XML = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Starts the SpriteForge MCP tray and server at logon.</Description>
  </RegistrationInfo>
  <Triggers>
    <LogonTrigger><Enabled>true</Enabled><UserId>{user}</UserId></LogonTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <UserId>{user}</UserId>
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <Priority>4</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec><Command>{program}</Command><Arguments>{arguments}</Arguments></Exec>
  </Actions>
</Task>"""


class AutostartError(RuntimeError):
    """Task Scheduler refused or failed an operation."""


def tray_executable() -> Path:
    sibling = Path(sys.executable).with_name(f"{TRAY_PROGRAM}.exe")
    if sibling.is_file():
        return sibling.resolve()
    found = shutil.which(TRAY_PROGRAM)
    if found:
        return Path(found).resolve()
    raise FileNotFoundError(f"{TRAY_PROGRAM}.exe was not found")


def tray_arguments(root: Path) -> str:
    arguments = [START_FLAG]
    if root.resolve() != default_root().resolve():
        arguments += ["--data-root", str(root.resolve())]
    return subprocess.list2cmdline(arguments)


# --- Task Scheduler -----------------------------------------------------------------------


def user_sid() -> str:
    import win32api
    import win32con
    import win32security

    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    user = win32security.GetTokenInformation(token, win32security.TokenUser)[0]
    return win32security.ConvertSidToStringSid(user)


def task_name() -> str:
    """Task names are shared by all users of the PC, so the name carries the user's SID."""
    return f"{mutex_name('Logon').rpartition(chr(92))[2]}-{user_sid()}"


def _code(error) -> int:
    inner = error.excepinfo[5] if error.excepinfo else None
    return (inner or error.hresult) & 0xFFFFFFFF


@contextmanager
def _task_folder():
    """The scheduler's root folder.

    COM is started once per calling thread and left open until the thread ends: closing it while
    a caller still holds a scheduler object makes that object's release an access violation.
    """
    import pythoncom
    from win32com.client import dynamic

    if not getattr(_com, "started", False):
        pythoncom.CoInitialize()
        _com.started = True
    try:
        service = dynamic.Dispatch("Schedule.Service")
        service.Connect()
        yield service.GetFolder("\\")
    except pythoncom.com_error as error:
        raise AutostartError(f"Task Scheduler reported an error (0x{_code(error):08X})") from error


def _find(folder):
    import pythoncom

    try:
        return folder.GetTask(task_name())
    except pythoncom.com_error as error:
        if _code(error) in NOT_FOUND:
            return None
        raise


def _task(include_disabled: bool = False) -> tuple[str, str] | None:
    """Program and arguments of the logon task."""
    with _task_folder() as folder:
        task = _find(folder)
        if task is None or not (task.Enabled or include_disabled):
            return None
        action = task.Definition.Actions.Item(1)
        if action.Type != TASK_ACTION_EXEC:
            return None
        return action.Path, action.Arguments or ""


def _register(program: str, arguments: str) -> None:
    xml = TASK_XML.format(
        user=user_sid(), program=escape(program), arguments=escape(arguments)
    )
    with _task_folder() as folder:
        folder.RegisterTask(
            task_name(), xml, TASK_CREATE_OR_UPDATE, None, None, TASK_LOGON_INTERACTIVE_TOKEN
        )


def _delete_task() -> None:
    with _task_folder() as folder:
        if _find(folder) is not None:
            folder.DeleteTask(task_name(), 0)


# --- Run value of 0.1.0.0 and earlier -----------------------------------------------------


def _read_value(path: str):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as key:
            return winreg.QueryValueEx(key, VALUE_NAME)[0]
    except FileNotFoundError:
        return None


def _legacy() -> tuple[str, str] | None:
    """Program and arguments of the Run value; None when unset or not a quoted path."""
    value = _read_value(RUN_KEY)
    if not isinstance(value, str) or not value.startswith('"'):
        return None
    program, quote, arguments = value[1:].partition('"')
    return (program, arguments.strip()) if program and quote else None


def _legacy_turned_off() -> bool:
    state = _read_value(APPROVED_KEY)
    return isinstance(state, bytes) and bool(state) and bool(state[0] & 1)


def _delete_legacy() -> None:
    for path in (RUN_KEY, APPROVED_KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, VALUE_NAME)
        except FileNotFoundError:
            pass


def migrate() -> bool:
    """Replace a Run value by the task, keeping what it starts and whether it was turned off."""
    entry = _legacy()
    if entry is None:
        return False
    if not _legacy_turned_off() and _task(include_disabled=True) is None:
        _register(*entry)
    _delete_legacy()
    return True


# --- operations ---------------------------------------------------------------------------


def current() -> tuple[str, str] | None:
    """Program and arguments started at logon."""
    return _task() or (None if _legacy_turned_off() else _legacy())


def is_enabled() -> bool:
    """For the tray menu, which must open even if Task Scheduler does not answer."""
    try:
        return current() is not None
    except AutostartError:
        return False


def enable(root: Path) -> dict:
    _register(str(tray_executable()), tray_arguments(root))
    _delete_legacy()
    return status()


def disable(only_this_installation: bool = False) -> dict:
    """Remove the logon start. With `only_this_installation` (used by the uninstaller), an entry
    that starts another copy of SpriteForge, such as a development venv, is left alone."""

    def ours(entry: tuple[str, str] | None) -> bool:
        if not only_this_installation:
            return True
        here = Path(sys.executable).resolve().parent
        return entry is not None and Path(entry[0]).parent.resolve() == here

    if ours(_task(include_disabled=True)):
        _delete_task()
    if ours(_legacy()):
        _delete_legacy()
    return status()


def status() -> dict:
    entry = current()
    command = f'"{entry[0]}" {entry[1]}'.rstrip() if entry else None
    return {"autostart": entry is not None, "command": command}
