"""How SpriteForge starts its own programs, from a development venv or an MSI installation.

In a venv the programs are `python.exe`/`pythonw.exe -m spriteforge_mcp`. The MSI installs a
frozen (PyInstaller) build instead, where every program is an executable in one folder:

- `spriteforge.exe`: the CLI (console),
- `spriteforgew.exe`: the same CLI without a console window, used to run the daemon,
- `spriteforge-tray.exe`: the tray.
"""

import sys
from pathlib import Path

CONSOLE_PROGRAM = "spriteforge.exe"
WINDOWLESS_PROGRAM = "spriteforgew.exe"
TRAY_PROGRAM = "spriteforge-tray.exe"
FROZEN_PROGRAMS = {CONSOLE_PROGRAM, WINDOWLESS_PROGRAM, TRAY_PROGRAM}
INTERPRETERS = {"python.exe", "pythonw.exe"}


def frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def program_folder() -> Path:
    return Path(sys.executable).resolve().parent


def module_arguments() -> list[str]:
    """What follows the executable before SpriteForge's own CLI arguments."""
    return [] if frozen() else ["-m", "spriteforge_mcp"]


def windowless_executable() -> Path:
    """The executable that runs the daemon without a console window."""
    if frozen():
        candidate = program_folder() / WINDOWLESS_PROGRAM
    else:
        # pythonw.exe is a GUI-subsystem interpreter, so no console is created for it.
        candidate = Path(sys.executable).with_name("pythonw.exe")
    if not candidate.is_file():
        raise FileNotFoundError(f"{candidate.name} is required to run the daemon without a window")
    return candidate


def cli_command() -> list[str]:
    """Command prefix for running the CLI from another SpriteForge program."""
    if frozen():
        return [str(program_folder() / CONSOLE_PROGRAM)]
    return [sys.executable, *module_arguments()]


def known_program(path: Path) -> bool:
    return path.name.casefold() in (FROZEN_PROGRAMS if frozen() else INTERPRETERS)
