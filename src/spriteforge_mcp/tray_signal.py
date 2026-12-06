"""Ask a running tray to exit, through a named event in the user's Windows session.

The installer uses this (`spriteforge tray-exit`) so that the tray's files are not in use when
SpriteForge is uninstalled or upgraded. Only programs in the same session can set the event.
"""

import ctypes
import time
from ctypes import wintypes

from spriteforge_mcp.security import mutex_name

EVENT_MODIFY_STATE = 0x0002
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0


def kernel():
    library = ctypes.WinDLL("kernel32", use_last_error=True)
    library.CreateEventW.argtypes = [
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    ]
    library.CreateEventW.restype = wintypes.HANDLE
    library.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    library.OpenEventW.restype = wintypes.HANDLE
    library.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    library.OpenMutexW.restype = wintypes.HANDLE
    library.SetEvent.argtypes = [wintypes.HANDLE]
    library.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    library.WaitForSingleObject.restype = wintypes.DWORD
    library.CloseHandle.argtypes = [wintypes.HANDLE]
    return library


def event_name() -> str:
    return mutex_name("TrayExit")


def tray_running() -> bool:
    """True while a SpriteForge tray holds its session mutex."""
    library = kernel()
    handle = library.OpenMutexW(SYNCHRONIZE, False, mutex_name("Tray"))
    if not handle:
        return False
    library.CloseHandle(handle)
    return True


class ExitListener:
    """Created by the tray; `wait` returns True once another program asked it to exit."""

    def __init__(self):
        self.library = kernel()
        self.handle = self.library.CreateEventW(None, False, False, event_name())
        if not self.handle:
            raise ctypes.WinError(ctypes.get_last_error())

    def wait(self, milliseconds: int) -> bool:
        return self.library.WaitForSingleObject(self.handle, milliseconds) == WAIT_OBJECT_0

    def close(self) -> None:
        if self.handle:
            self.library.CloseHandle(self.handle)
            self.handle = None


def request_exit(timeout: float = 15) -> dict:
    """Ask the tray to exit (the server keeps running) and wait until it has."""
    if not tray_running():
        return {"state": "not_running"}
    library = kernel()
    handle = library.OpenEventW(EVENT_MODIFY_STATE, False, event_name())
    if not handle:
        return {"state": "unsupported", "message": "The running tray cannot be asked to exit"}
    try:
        library.SetEvent(handle)
    finally:
        library.CloseHandle(handle)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not tray_running():
            return {"state": "exited"}
        time.sleep(0.2)
    return {"state": "timeout", "message": "The tray did not exit in time"}
