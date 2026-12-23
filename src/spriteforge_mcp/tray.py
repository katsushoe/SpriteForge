"""Notification-area controller. Lifecycle always goes through the CLI; it never kills a PID.

The menu follows the layout shared by the other local MCP products (Itoguruma, Moyai,
Kotodama): an "MCP server" submenu with the state, "Check status", "Start" and "Stop", plus
top-level logs/settings/updates/about items and an exit item. Text is English or Japanese
following the Windows display language.
"""

import ctypes
import json
import logging
import os
import subprocess
import threading
import time
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path

from spriteforge_mcp import __version__, autostart, launcher
from spriteforge_mcp.config import Paths, Settings
from spriteforge_mcp.logging_config import configure_logging
from spriteforge_mcp.runtime import Manager
from spriteforge_mcp.security import AlreadyRunning, local_token, singleton
from spriteforge_mcp.tray_signal import ExitListener
from spriteforge_mcp.update_apply import ApplyError, apply_update, last_result
from spriteforge_mcp.updater import (
    REPOSITORY,
    UpdateError,
    check_updates,
    download_update,
    staged_status,
)

PRODUCT = "SpriteForge MCP"
MB_OK, MB_YESNO = 0x0, 0x4
MB_ICONERROR, MB_ICONWARNING, MB_ICONINFORMATION = 0x10, 0x30, 0x40
MB_DEFBUTTON2, MB_SETFOREGROUND = 0x100, 0x10000
IDOK, IDCANCEL, IDYES, IDNO = 1, 2, 6, 7
WM_COMMAND = 0x0111
# Posted to the tray icon's window so that icon changes run on the icon's own thread.
WM_APP_REFRESH = 0x8000 + 1


def post_message(hwnd: int, message: int) -> bool:
    if os.name != "nt":
        return False
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    return bool(user32.PostMessageW(hwnd, message, 0, 0))
DIALOG_CLASS = "#32770"

TEXT = {
    "server": ("MCP server", "MCPサーバー"),
    "check": ("Check status", "状態を確認"),
    "start": ("Start", "起動"),
    "stop": ("Stop", "停止"),
    "restart": ("Restart", "再起動"),
    "logs": ("Open logs", "ログを開く"),
    "data": ("Open data folder", "データフォルダーを開く"),
    "settings": ("Settings...", "設定..."),
    "autostart": ("Start at Windows logon", "Windowsログオン時に起動"),
    "updates": ("Updates", "更新"),
    "check_updates": ("Check for updates", "更新を確認"),
    "notes": ("Release notes", "リリースノート"),
    "download": ("Download update", "更新をダウンロード"),
    "install": ("Install and restart", "インストールして再起動"),
    "staged": (
        "Update {version} was downloaded and verified. Use Install and restart to install it.",
        "更新 {version} をダウンロードして検証しました。「インストールして再起動」で適用できます。",
    ),
    "update_found": (
        "SpriteForge {version} is available. Open Updates in the tray menu to download it.",
        "SpriteForge {version} が公開されています。トレイの「更新」からダウンロードできます。",
    ),
    "confirm_install": (
        "Installing update {version} stops the MCP server (running jobs are interrupted and can "
        "be retried) and closes the tray. Windows Installer then shows its progress, and "
        "SpriteForge starts again afterwards; if the installation fails, the current version is "
        "kept. Install now?",
        "更新 {version} をインストールすると、MCPサーバーを停止し（実行中のジョブは中断され、"
        "後で再実行できます）、トレイも終了します。続いてWindowsインストーラーが進行状況を表示し、"
        "完了後にSpriteForgeが再び起動します。失敗した場合は現在の版のまま残ります。"
        "インストールしますか？",
    ),
    "install_refused": (
        "The update was not installed: {reason}",
        "更新をインストールしませんでした: {reason}",
    ),
    "last_apply_failed": (
        "Installing update {version} failed ({state}, code {code}). The previous version is "
        "running. See {log}.",
        "更新 {version} のインストールに失敗しました（{state}、コード {code}）。"
        "以前の版で起動しています。詳細: {log}",
    ),
    "download_failed": (
        "The update was not saved: {reason}",
        "更新を保存しませんでした: {reason}",
    ),
    "not_checked": ("Not checked", "未確認"),
    "about": ("About SpriteForge", "SpriteForgeについて"),
    "exit": ("Exit tray", "トレイを終了"),
    "exit_stop": ("Exit and stop server", "終了してサーバーを停止"),
    "running": ("Status: running", "状態: 実行中"),
    "stopped": ("Status: stopped", "状態: 停止"),
    "starting": ("Status: starting...", "状態: 起動中..."),
    "stopping": ("Status: stopping...", "状態: 停止中..."),
    "error": ("Status: error", "状態: エラー"),
    "pid": ("PID", "PID"),
    "endpoint": ("Endpoint", "接続先"),
    "uptime": ("Uptime", "稼働時間"),
    "jobs": ("Jobs: {active} active / {queued} queued", "ジョブ: 実行中 {active} / 待機 {queued}"),
    "confirm_stop": (
        "Stopping the MCP server disconnects every Codex and Claude Code session that uses "
        "SpriteForge until it is started again. Stop the server?",
        "MCPサーバーを停止すると、再び起動するまでSpriteForgeを使うCodexとClaude Codeの"
        "すべてのセッションが切断されます。停止しますか？",
    ),
    "confirm_restart": (
        "Restarting the MCP server briefly disconnects every Codex and Claude Code session that "
        "uses SpriteForge. Restart the server?",
        "MCPサーバーを再起動すると、SpriteForgeを使うCodexとClaude Codeのすべてのセッションが"
        "一時的に切断されます。再起動しますか？",
    ),
    "failed": (
        "Operation failed. See runtime\\tray.log in the SpriteForge data folder.",
        "操作に失敗しました。SpriteForgeのデータフォルダー内の "
        "runtime\\tray.log を確認してください。",
    ),
    "already": (
        "The SpriteForge tray is already running.",
        "SpriteForgeのトレイは既に起動しています。",
    ),
    "about_text": (
        "SpriteForge MCP {version}\nUser-managed sprite workflow MCP server.\nData: {root}",
        "SpriteForge MCP {version}\n"
        "ユーザーが管理するスプライト制作用MCPサーバーです。\nデータ: {root}",
    ),
}


def display_language() -> str:
    """'ja' when the Windows display language is Japanese, otherwise 'en'."""
    if os.name != "nt":
        return "en"
    primary = ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF
    return "ja" if primary == 0x11 else "en"


class DialogRegistry:
    """Tracks the tray's open message boxes so that exiting can answer them.

    A message box blocks the tray's worker thread, and the tray waits for that thread before
    it releases its session mutex. Without this, a dialog left open (for example the notice
    about a failed update) kept the tray alive and `spriteforge tray-exit` timed out.
    """

    def __init__(self):
        self.lock = threading.Lock()
        self.open: dict[int, int] = {}  # thread id -> command that answers its dialog safely
        self.closing = False

    def show(self, text: str, flags: int) -> int:
        # Yes/No boxes are answered "No". An OK-only box ignores a posted IDOK but closes on
        # IDCANCEL (the Esc key), and MessageBoxW then returns IDOK.
        yes_no = flags & MB_YESNO == MB_YESNO
        command, answer = (IDNO, IDNO) if yes_no else (IDCANCEL, IDOK)
        thread = ctypes.windll.kernel32.GetCurrentThreadId()
        with self.lock:
            if self.closing:
                return answer
            self.open[thread] = command
        try:
            return ctypes.windll.user32.MessageBoxW(None, text, PRODUCT, flags | MB_SETFOREGROUND)
        finally:
            with self.lock:
                self.open.pop(thread, None)

    def dismiss(self, timeout: float = 5) -> bool:
        """Answer open dialogs with No/OK and refuse new ones; True once none is open."""
        with self.lock:
            self.closing = True
        deadline = time.monotonic() + timeout
        while True:
            with self.lock:
                targets = dict(self.open)
            if not targets:
                return True
            for thread, command in targets.items():
                for window in dialog_windows(thread):
                    ctypes.windll.user32.PostMessageW(
                        wintypes.HWND(window), WM_COMMAND, wintypes.WPARAM(command), 0
                    )
            if time.monotonic() >= deadline:
                return False
            # The dialog may not have a window yet; post again until its thread returns.
            time.sleep(0.1)


def dialog_windows(thread: int) -> list[int]:
    user32 = ctypes.windll.user32
    found: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def collect(window, _):
        name = ctypes.create_unicode_buffer(16)
        user32.GetClassNameW(wintypes.HWND(window), name, len(name))
        if name.value == DIALOG_CLASS:
            found.append(window)
        return True

    user32.EnumThreadWindows(thread, collect, 0)
    return found


DIALOGS = DialogRegistry()


def message_box(text: str, flags: int) -> int:
    if os.name != "nt":
        return 0
    return DIALOGS.show(text, flags)


class TrayController:
    def __init__(self, paths: Paths, settings: Settings, language: str | None = None):
        self.paths = paths
        self.settings = settings
        self.language = language or display_language()
        self.status: dict = {"state": "stopped"}
        self.busy = False
        self.update = {"message": None, "download_available": False, "apply_available": False}
        self.announced = None
        self.closed = threading.Event()
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.icon = None
        # The icon starts without a lamp until the first status check.
        self.lamp: str | None = None
        self.lamp_images: dict = {}
        self.lamp_lock = threading.Lock()
        # Set by run_tray once the icon's window handles WM_APP_REFRESH.
        self.refresh_on_icon_thread = False

    def t(self, key: str, **values) -> str:
        english, japanese = TEXT[key]
        return (japanese if self.language == "ja" else english).format(**values)

    # --- state and messages -------------------------------------------------------------

    def refresh(self) -> None:
        """Show the latest state on the icon, from whichever thread noticed the change.

        Status polling and operations run on worker threads, but Windows did not redraw a tray
        icon changed from those threads until the menu was opened. Once the icon's window
        exists the change is posted to the icon's own thread instead.
        """
        if not self.icon:
            return
        hwnd = getattr(self.icon, "_hwnd", None)
        if self.refresh_on_icon_thread and hwnd:
            post_message(hwnd, WM_APP_REFRESH)
        else:
            self.apply_refresh()

    def apply_refresh(self) -> None:
        if self.icon:
            self.icon.title = f"{PRODUCT} - {self.state_text()}"
            self.update_lamp()
            self.icon.update_menu()

    def update_lamp(self) -> None:
        """Show the server state lamp on the tray icon; the image changes only with the lamp."""
        lamp = lamp_state(self.status)
        with self.lamp_lock:
            if lamp == self.lamp:
                return
            if lamp not in self.lamp_images:
                self.lamp_images[lamp] = create_image(lamp)
            self.icon.icon = self.lamp_images[lamp]
            self.lamp = lamp

    def state_text(self) -> str:
        state = self.status.get("state", "error")
        return self.t(state if state in {"running", "stopped", "starting", "stopping"} else "error")

    def detail_lines(self) -> list[str]:
        if self.status.get("state") != "running":
            return []
        return [
            f"{self.t('pid')}: {self.status.get('pid', '-')}",
            f"{self.t('endpoint')}: {self.status.get('endpoint', '-')}",
            f"{self.t('uptime')}: {int(self.status.get('uptime_seconds', 0))}s",
            self.t(
                "jobs",
                active=self.status.get("active_jobs", 0),
                queued=self.status.get("queued_jobs", 0),
            ),
        ]

    def notify(self, text: str) -> None:
        if self.icon:
            self.icon.notify(text, PRODUCT)

    def confirm(self, key: str) -> bool:
        return self.confirm_text(self.t(key))

    def confirm_text(self, text: str) -> bool:
        return message_box(text, MB_YESNO | MB_ICONWARNING | MB_DEFBUTTON2) == IDYES

    def report_error(self) -> None:
        logging.getLogger(__name__).exception("Tray operation failed")
        self.status = {"state": "error"}
        message_box(self.t("failed"), MB_OK | MB_ICONERROR)

    def submit(self, operation) -> None:
        def run():
            try:
                operation()
            except Exception:
                self.report_error()
            finally:
                self.busy = False
                self.refresh()

        self.executor.submit(run)

    # --- operations ---------------------------------------------------------------------

    def lifecycle(self, command: str) -> None:
        self.busy = True
        self.status = {"state": "stopping" if command == "stop" else "starting"}
        self.refresh()
        process = subprocess.run(
            [*launcher.cli_command(), "--data-root", str(self.paths.root), command],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
            timeout=self.settings.startup_timeout + self.settings.shutdown_timeout + 15,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
        self.status = json.loads(process.stdout)

    def request(self, command: str) -> None:
        """Menu entry for start/stop/restart; disruptive operations ask first.

        The question must not be shown on the tray icon's own thread: pystray's hidden window
        refuses to give up activation there, so the dialog's buttons would not react to clicks.
        """
        if self.busy:
            return
        ask = command in {"stop", "restart"} and self.status.get("state") == "running"

        def run():
            if not ask or self.confirm(f"confirm_{command}"):
                self.lifecycle(command)

        self.busy = True
        self.submit(run)

    def check_status(self) -> None:
        self.status = Manager(self.paths, self.settings).status()
        self.notify(" / ".join([self.state_text(), *self.detail_lines()[:2]]))

    def check_update(self, announce: bool = False) -> None:
        """Ask GitHub for releases; `announce` notifies once per newly found version."""
        result = check_updates(prereleases=self.settings.update_prereleases)
        staged = staged_status(self.paths)
        if staged["state"] == "staged":
            # A verified package is already here: offer to install it instead of downloading.
            result = {
                **result,
                "message": self.t("staged", version=staged["version"]),
                "download_available": result.get("download_available", False)
                and result.get("version") != staged["version"],
                "apply_available": True,
            }
        self.update = result
        version = result.get("version")
        if announce and result.get("download_available") and version != self.announced:
            self.announced = version
            self.notify(self.t("update_found", version=version))

    def periodic_check(self) -> None:
        hours = self.settings.update_check_hours
        while hours and not self.closed.wait(hours * 3600):
            self.submit(lambda: self.check_update(announce=True))

    def report_last_apply(self) -> None:
        """Tell the user once when the previous install attempt did not succeed."""
        result = last_result(self.paths)
        if not result or result.get("state") == "installed" or result.get("reported"):
            return
        message_box(
            self.t(
                "last_apply_failed",
                version=result.get("version", "?"),
                state=result.get("state", "?"),
                code=result.get("exit_code"),
                log=result.get("log", "-"),
            ),
            MB_OK | MB_ICONWARNING,
        )
        from spriteforge_mcp.config import write_json
        from spriteforge_mcp.update_apply import RESULT_NAME
        from spriteforge_mcp.updater import updates_dir

        write_json(updates_dir(self.paths) / RESULT_NAME, {**result, "reported": True})

    def install(self) -> None:
        staged = staged_status(self.paths)
        if staged["state"] != "staged":
            message_box(
                self.t("install_refused", reason=staged.get("message", staged["state"])),
                MB_OK | MB_ICONWARNING,
            )
            return
        if not self.confirm_text(self.t("confirm_install", version=staged["version"])):
            return
        self.busy = True
        self.status = {"state": "stopping"}
        self.refresh()
        try:
            apply_update(self.paths, self.settings, wait_pid=os.getpid(), from_tray=True)
        except ApplyError as error:
            # Fixed texts without credentials.
            message_box(self.t("install_refused", reason=error), MB_OK | MB_ICONWARNING)
            return
        # The helper waits for this process to exit before it runs the installer.
        self.exit()

    def download(self) -> None:
        self.busy = True
        self.refresh()
        try:
            result = download_update(self.paths, prereleases=self.settings.update_prereleases)
        except UpdateError as error:
            # Fixed texts without URLs, paths or credentials.
            text = self.t("download_failed", reason=error)
            message_box(text, MB_OK | MB_ICONWARNING)
            return
        if result.get("state") == "staged":
            text = self.t("staged", version=result["version"])
            self.update = {
                **self.update,
                "message": text,
                "download_available": False,
                "apply_available": True,
            }
            self.notify(text)
        else:
            self.update = {**self.update, "message": result.get("message"),
                           "download_available": False}

    def about(self) -> None:
        message_box(
            self.t("about_text", version=__version__, root=self.paths.root),
            MB_OK | MB_ICONINFORMATION,
        )

    def exit(self, stop_daemon: bool = False) -> None:
        if stop_daemon:
            self.lifecycle("stop")
        self.closed.set()
        if self.icon:
            self.icon.stop()

    def request_exit_and_stop(self) -> None:
        if self.busy:
            return
        ask = self.status.get("state") == "running"

        def run():
            if not ask or self.confirm("confirm_stop"):
                self.exit(True)

        self.busy = True
        self.submit(run)

    def poll(self) -> None:
        while not self.closed.is_set():
            if not self.busy:
                try:
                    self.status = Manager(self.paths, self.settings).status()
                    self.refresh()
                except Exception:
                    logging.getLogger(__name__).exception("Status polling failed")
            if self.closed.wait(self.settings.tray_poll_seconds):
                return

    def toggle_autostart(self) -> None:
        if autostart.is_enabled():
            autostart.disable()
        else:
            autostart.enable(self.paths.root)

    def start_if_stopped(self) -> None:
        """Logon start: bring the server up unless it is already running."""
        if Manager(self.paths, self.settings).status().get("state") != "running":
            self.lifecycle("start")

    def open_path(self, path) -> None:
        os.startfile(str(path))

    # --- menu ---------------------------------------------------------------------------

    def server_menu(self):
        from pystray import Menu, MenuItem

        running = self.status.get("state") == "running"
        details = [MenuItem(line, None, enabled=False) for line in self.detail_lines()]
        return Menu(
            MenuItem(lambda item: self.state_text(), None, enabled=False),
            *details,
            Menu.SEPARATOR,
            MenuItem(self.t("check"), lambda: self.submit(self.check_status)),
            MenuItem(
                self.t("start"),
                lambda: self.request("start"),
                enabled=lambda item: not self.busy and self.status.get("state") != "running",
            ),
            MenuItem(
                self.t("stop"),
                lambda: self.request("stop"),
                enabled=lambda item: not self.busy and self.status.get("state") == "running",
            ),
            MenuItem(
                self.t("restart"),
                lambda: self.request("restart"),
                enabled=lambda item: not self.busy and running,
            ),
        )

    def updates_menu(self):
        from pystray import Menu, MenuItem

        return Menu(
            MenuItem(
                lambda item: (self.update["message"] or self.t("not_checked"))[:180],
                None,
                enabled=False,
            ),
            MenuItem(self.t("check_updates"), lambda: self.submit(self.check_update)),
            MenuItem(self.t("notes"), lambda: webbrowser.open(f"{REPOSITORY}/releases")),
            MenuItem(
                self.t("download"),
                lambda: self.submit(self.download),
                enabled=lambda item: not self.busy and bool(self.update.get("download_available")),
            ),
            MenuItem(
                self.t("install"),
                lambda: self.submit(self.install),
                enabled=lambda item: not self.busy and bool(self.update.get("apply_available")),
            ),
        )

    def menu(self):
        from pystray import Menu, MenuItem

        return Menu(
            # pystray rebuilds a callable submenu each time the menu opens, so the server
            # state and enabled items always reflect the latest status.
            MenuItem(self.t("server"), Menu(lambda: self.server_menu().items)),
            Menu.SEPARATOR,
            MenuItem(self.t("logs"), lambda: self.submit(lambda: self.open_path(self.paths.log))),
            MenuItem(
                self.t("data"), lambda: self.submit(lambda: self.open_path(self.paths.root))
            ),
            MenuItem(
                self.t("settings"),
                lambda: self.submit(lambda: self.open_path(self.paths.settings_file)),
            ),
            MenuItem(
                self.t("autostart"),
                lambda: self.submit(self.toggle_autostart),
                checked=lambda item: autostart.is_enabled(),
            ),
            MenuItem(self.t("updates"), self.updates_menu()),
            MenuItem(self.t("about"), lambda: self.submit(self.about)),
            Menu.SEPARATOR,
            MenuItem(self.t("exit"), lambda: self.exit()),
            MenuItem(self.t("exit_stop"), lambda: self.request_exit_and_stop()),
        )


# Server state lamp colours, the same values as the Itoguruma, Moyai, Kugutsu and Githubie trays.
LAMP_COLORS = {
    "running": (40, 190, 70),
    "transitioning": (240, 170, 30),
    "error": (215, 50, 45),
    "stopped": (150, 150, 150),
}


def lamp_state(status: dict | None) -> str | None:
    """Lamp for a server status; None (not checked yet) shows the icon without a lamp."""
    if status is None:
        return None
    state = status.get("state")
    if state == "running":
        return "running"
    if state in {"starting", "stopping"}:
        return "transitioning"
    if state == "stopped":
        return "stopped"
    return "error"


def create_image(lamp: str | None = None):
    """The tray icon; `lamp` adds the server state lamp at the bottom right."""
    from PIL import Image, ImageDraw

    size = 64
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    # A small pixel-art "sprite" mark: 8x8 grid scaled up.
    pattern = ["..####..", ".#####..", "##.##.##", "########", "##....##", ".######.", "..#..#..",
               ".##..##."]
    for y, row in enumerate(pattern):
        for x, cell in enumerate(row):
            if cell == "#":
                draw.rectangle((x * 8, y * 8, x * 8 + 7, y * 8 + 7), fill="#52b788")
    if lamp is None:
        return image
    # Like the other trays: a filled circle half the icon wide with a white rim 1/7 of its
    # diameter. Drawn 4x larger and reduced, so the circle edge is smooth.
    scale = 4
    diameter = size // 2 * scale
    rim = diameter / 7
    layer = Image.new("RGBA", (size * scale, size * scale), (0, 0, 0, 0))
    lamp_draw = ImageDraw.Draw(layer)
    left = size * scale - diameter
    lamp_draw.ellipse((left, left, size * scale - 1, size * scale - 1), fill=(255, 255, 255, 255))
    lamp_draw.ellipse(
        (left + rim, left + rim, size * scale - 1 - rim, size * scale - 1 - rim),
        fill=(*LAMP_COLORS[lamp], 255),
    )
    return Image.alpha_composite(image, layer.resize((size, size), Image.Resampling.LANCZOS))


def run_tray(paths: Paths, settings: Settings, start_server: bool = False) -> None:
    from pystray import Icon

    try:
        guard = singleton("Tray")
        guard.__enter__()
    except AlreadyRunning:
        message_box(TrayController(paths, settings).t("already"), MB_OK | MB_ICONINFORMATION)
        return
    try:
        paths.initialize()
        token = local_token(paths) if paths.secret.exists() else ""
        configure_logging(paths, token, tray=True)
        try:
            autostart.migrate()
        except Exception:
            logging.getLogger(__name__).exception("Logon start could not be moved to a task")
        controller = TrayController(paths, settings)
        icon = Icon("SpriteForgeMCP", create_image(), PRODUCT, controller.menu())
        controller.icon = icon
        # pystray (win32 backend) dispatches window messages through this table on the icon's
        # thread; other backends have no such table and refresh directly.
        handlers = getattr(icon, "_message_handlers", None)
        if isinstance(handlers, dict):
            handlers[WM_APP_REFRESH] = lambda wparam, lparam: controller.apply_refresh()
            controller.refresh_on_icon_thread = True

        def setup(icon):
            icon.visible = True
            if start_server:
                controller.busy = True
                controller.submit(controller.start_if_stopped)
            threading.Thread(target=controller.poll, daemon=True).start()

            def delayed_check():
                if not controller.closed.wait(5):
                    controller.submit(controller.report_last_apply)
                    if settings.update_check_hours:
                        controller.submit(lambda: controller.check_update(announce=True))

            threading.Thread(target=delayed_check, daemon=True).start()
            threading.Thread(target=controller.periodic_check, daemon=True).start()

            def exit_on_request():
                # `spriteforge tray-exit` (used by the installer); the server keeps running.
                while not controller.closed.is_set():
                    if listener.wait(500):
                        controller.exit()
                        return

            threading.Thread(target=exit_on_request, daemon=True).start()

        listener = ExitListener()
        try:
            icon.run(setup)
        finally:
            controller.closed.set()
            # A dialog left open would block the worker below, keep the session mutex and
            # leave a tray that no longer listens for exit requests.
            if not DIALOGS.dismiss():
                logging.getLogger(__name__).warning("A tray dialog did not close on exit")
            listener.close()
            controller.executor.shutdown(wait=True, cancel_futures=True)
    finally:
        guard.__exit__(None, None, None)


def main(argv: list[str] | None = None) -> int:
    """Windowless entry point (gui-script `spriteforge-tray`)."""
    import argparse

    parser = argparse.ArgumentParser(prog="spriteforge-tray")
    parser.add_argument("--data-root", type=Path)
    parser.add_argument(
        autostart.START_FLAG, action="store_true", help="Start the MCP server if it is stopped"
    )
    args = parser.parse_args(argv)
    paths = Paths(args.data_root)
    try:
        run_tray(paths, paths.settings(), start_server=args.start_server)
    except Exception:
        try:
            configure_logging(paths, tray=True)
            logging.getLogger(__name__).exception("Tray failed to start")
        except Exception:
            pass
        message_box(TEXT["failed"][1 if display_language() == "ja" else 0], MB_OK | MB_ICONERROR)
        return 1
    return 0
