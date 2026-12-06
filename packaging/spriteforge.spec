# PyInstaller spec: one folder holding the three SpriteForge programs for the MSI.
# Run through packaging/build-msi.ps1, which passes the version.
import os

from PyInstaller.utils.hooks import collect_data_files, collect_submodules

HERE = os.path.dirname(os.path.abspath(SPEC))  # noqa: F821 (defined by PyInstaller)
SOURCE = os.path.join(HERE, "..", "src")
VERSION_FILE = os.environ.get("SPRITEFORGE_VERSION_FILE")

hidden = (
    collect_submodules("spriteforge_mcp")
    + collect_submodules("uvicorn")
    + collect_submodules("mcp", filter=lambda name: not name.startswith("mcp.cli"))
    + ["pystray._win32"]
)
datas = collect_data_files("mcp")


def analysis(script):
    return Analysis(  # noqa: F821
        [os.path.join(HERE, script)],
        pathex=[SOURCE],
        hiddenimports=hidden,
        datas=datas,
        excludes=["tkinter", "pytest"],
        noarchive=False,
    )


cli = analysis("entry_cli.py")
tray = analysis("entry_tray.py")


def program(built, name, console):
    return EXE(  # noqa: F821
        PYZ(built.pure),  # noqa: F821
        built.scripts,
        [],
        exclude_binaries=True,
        name=name,
        console=console,
        upx=False,
        version=VERSION_FILE,
    )


COLLECT(  # noqa: F821
    program(cli, "spriteforge", True),
    program(cli, "spriteforgew", False),
    program(tray, "spriteforge-tray", False),
    cli.binaries + tray.binaries,
    cli.datas + tray.datas,
    upx=False,
    name="SpriteForgeMCP",
)
