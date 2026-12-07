"""Per-user logon start: one value under HKCU\\...\\Run launches the tray, which starts the daemon.

Only the current user's Run key is touched (no machine-wide registration, no elevation). The
installer sets the initial value through `spriteforge autostart enable|disable`, and the tray
menu toggles the same value.
"""

import shutil
import sys
import winreg
from pathlib import Path

from spriteforge_mcp.locations import default_root

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "SpriteForgeMCP"
TRAY_PROGRAM = "spriteforge-tray"
START_FLAG = "--start-server"


def tray_executable() -> Path:
    sibling = Path(sys.executable).with_name(f"{TRAY_PROGRAM}.exe")
    if sibling.is_file():
        return sibling.resolve()
    found = shutil.which(TRAY_PROGRAM)
    if found:
        return Path(found).resolve()
    raise FileNotFoundError(f"{TRAY_PROGRAM}.exe was not found")


def command(root: Path) -> str:
    parts = [f'"{tray_executable()}"', START_FLAG]
    if root.resolve() != default_root().resolve():
        parts.append(f'--data-root "{root.resolve()}"')
    return " ".join(parts)


def current() -> str | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as key:
            value, kind = winreg.QueryValueEx(key, VALUE_NAME)
    except FileNotFoundError:
        return None
    return value if kind in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) else None


def is_enabled() -> bool:
    return current() is not None


def enable(root: Path) -> dict:
    value = command(root)
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        winreg.SetValueEx(key, VALUE_NAME, 0, winreg.REG_SZ, value)
    return status()


def registered_program() -> Path | None:
    """The executable the Run value starts, or None when unset or not a quoted path."""
    value = current()
    if not value or not value.startswith('"'):
        return None
    end = value.find('"', 1)
    return Path(value[1:end]) if end > 1 else None


def disable(only_this_installation: bool = False) -> dict:
    """Remove the Run value. With `only_this_installation` (used by the uninstaller), a value
    that starts another copy of SpriteForge, such as a development venv, is left alone."""
    if only_this_installation:
        program = registered_program()
        if program is None or program.parent.resolve() != Path(sys.executable).resolve().parent:
            return status()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, VALUE_NAME)
    except FileNotFoundError:
        pass
    return status()


def status() -> dict:
    value = current()
    return {"autostart": value is not None, "command": value}
