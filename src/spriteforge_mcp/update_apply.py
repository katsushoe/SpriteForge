"""Install a staged, verified update MSI through a helper that outlives SpriteForge.

The installed programs cannot be replaced while SpriteForge's own processes use them, so
installing is handed to a short PowerShell helper written to `<data-root>/updates/`:

1. the caller stops the daemon (running jobs become `interrupted` and can be retried),
2. the helper waits for the calling process (CLI or tray) to exit,
3. it checks the MSI's SHA-256 again and runs the system `msiexec.exe` with a visible
   progress bar and no forced reboot,
4. it writes the outcome to `apply-result.json` and starts the tray with `--start-server`.

Windows Installer runs the install as one transaction: when it fails or is cancelled the
previous version is restored, and step 4 still starts it again.
"""

import ctypes
import json
import os
import subprocess
from ctypes import wintypes
from pathlib import Path

from spriteforge_mcp import autostart
from spriteforge_mcp.config import Paths, Settings, atomic_write
from spriteforge_mcp.locations import default_root
from spriteforge_mcp.security import mutex_name
from spriteforge_mcp.updater import staged_record, staged_status, updates_dir

HELPER_NAME = "apply-update.ps1"
RESULT_NAME = "apply-result.json"
LOG_NAME = "apply-msiexec.log"
WAIT_SECONDS = 60


HELPER = r"""param(
    [Parameter(Mandatory)][string]$Msi,
    [Parameter(Mandatory)][string]$Sha256,
    [Parameter(Mandatory)][string]$Version,
    [Parameter(Mandatory)][string]$Result,
    [Parameter(Mandatory)][string]$Log,
    [Parameter(Mandatory)][string]$Installer,
    [int]$WaitPid = 0,
    [int]$WaitSeconds = 60,
    [string]$Tray = '',
    [string]$DataRoot = '',
    [string]$Record = ''
)
$ErrorActionPreference = 'Stop'

function Save-Result([string]$State, $Code, [string]$Message = '') {
    $data = [ordered]@{
        state = $State
        version = $Version
        exit_code = $Code
        finished_at = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        log = $Log
        message = $Message
    }
    $json = $data | ConvertTo-Json -Compress
    [IO.File]::WriteAllText($Result, $json, [Text.UTF8Encoding]::new($false))
}

try {
    if ($WaitPid -gt 0) {
        $waiting = Get-Process -Id $WaitPid -ErrorAction SilentlyContinue
        if ($waiting -and -not $waiting.WaitForExit($WaitSeconds * 1000)) {
            Save-Result 'caller_still_running' $null
            return
        }
    }
    # .NET directly: a PSModulePath inherited from PowerShell 7 can break Get-FileHash in 5.1.
    $stream = [IO.File]::OpenRead($Msi)
    try {
        $sha = [Security.Cryptography.SHA256]::Create()
        $actual = -join ($sha.ComputeHash($stream) | ForEach-Object { $_.ToString('x2') })
    } finally {
        $stream.Dispose()
    }
    if ($actual -ne $Sha256.ToLowerInvariant()) {
        Save-Result 'verification_failed' $null
        return
    }
    $arguments = @('/i', ('"{0}"' -f $Msi), '/passive', '/norestart', '/l*v', ('"{0}"' -f $Log))
    $process = Start-Process -FilePath $Installer -ArgumentList $arguments -Wait -PassThru
    $code = $process.ExitCode
    if ($code -eq 0 -or $code -eq 3010) {
        Save-Result 'installed' $code
        Remove-Item -LiteralPath $Msi -Force -ErrorAction SilentlyContinue
        if ($Record) { Remove-Item -LiteralPath $Record -Force -ErrorAction SilentlyContinue }
    } else {
        Save-Result 'failed' $code
    }
} catch {
    Save-Result 'error' $null $_.Exception.Message
} finally {
    if ($Tray -and (Test-Path -LiteralPath $Tray)) {
        $trayArguments = @('--start-server')
        if ($DataRoot) { $trayArguments += @('--data-root', ('"{0}"' -f $DataRoot)) }
        Start-Process -FilePath $Tray -ArgumentList $trayArguments
    }
}
"""


class ApplyError(Exception):
    """The update was not started; the message is safe to show."""


def system_installer() -> Path:
    return Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "msiexec.exe"


def powershell() -> Path:
    return (
        Path(os.environ.get("SystemRoot", r"C:\Windows"))
        / "System32"
        / "WindowsPowerShell"
        / "v1.0"
        / "powershell.exe"
    )


def tray_running() -> bool:
    """True while a SpriteForge tray holds its session mutex."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenMutexW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    synchronize = 0x00100000
    handle = kernel.OpenMutexW(synchronize, False, mutex_name("Tray"))
    if not handle:
        return False
    kernel.CloseHandle(handle)
    return True


def last_result(paths: Paths) -> dict | None:
    try:
        return json.loads((updates_dir(paths) / RESULT_NAME).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None


def helper_command(paths: Paths, status: dict, wait_pid: int) -> list[str]:
    folder = updates_dir(paths)
    command = [
        str(powershell()),
        "-NoProfile",
        "-NonInteractive",
        "-ExecutionPolicy",
        "Bypass",
        "-File",
        str(folder / HELPER_NAME),
        "-Msi",
        status["path"],
        "-Sha256",
        status["sha256"],
        "-Version",
        str(status["version"]),
        "-Result",
        str(folder / RESULT_NAME),
        "-Log",
        str(folder / LOG_NAME),
        "-Installer",
        str(system_installer()),
        "-WaitPid",
        str(wait_pid),
        "-WaitSeconds",
        str(WAIT_SECONDS),
        "-Record",
        str(staged_record(paths)),
    ]
    try:
        command += ["-Tray", str(autostart.tray_executable())]
    except FileNotFoundError:
        pass
    if paths.root.resolve() != default_root().resolve():
        command += ["-DataRoot", str(paths.root.resolve())]
    return command


def launch(command: list[str]) -> None:
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
    # Windows PowerShell 5.1 must not load PowerShell 7 modules from an inherited path.
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    options = dict(
        env=env,
        close_fds=True,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        # Leave a job object that would end the helper together with its caller.
        breakaway = flags | subprocess.CREATE_BREAKAWAY_FROM_JOB
        subprocess.Popen(command, creationflags=breakaway, **options)
    except PermissionError:
        subprocess.Popen(command, creationflags=flags, **options)


def apply_update(
    paths: Paths, settings: Settings, *, wait_pid: int, from_tray: bool = False
) -> dict:
    """Stop the daemon and hand the verified MSI to the helper; the caller must exit next."""
    status = staged_status(paths)
    if status["state"] != "staged":
        raise ApplyError(
            status.get("message") or "No verified update is staged; run `update download` first"
        )
    if not from_tray and tray_running():
        raise ApplyError(
            "Close the SpriteForge tray first, or use its Updates > Install and restart"
        )
    from spriteforge_mcp.runtime import Manager

    stopped = Manager(paths, settings).stop()
    if stopped.get("state") != "stopped":
        raise ApplyError("The MCP server did not stop; the update was not started")
    folder = updates_dir(paths)
    (folder / RESULT_NAME).unlink(missing_ok=True)
    # UTF-8 with BOM so Windows PowerShell 5.1 never guesses the encoding.
    atomic_write(folder / HELPER_NAME, HELPER.encode("utf-8-sig"))
    launch(helper_command(paths, status, wait_pid))
    return {
        "state": "installing",
        "version": status["version"],
        "message": "The installer starts when this program exits; SpriteForge restarts after it",
        "result_file": str(folder / RESULT_NAME),
        "log": str(folder / LOG_NAME),
    }
