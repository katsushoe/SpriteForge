# SpriteForge MCP

English | [日本語](README.ja.md)

A user-managed Windows 10/11 MCP daemon for pixel-art and sprite-animation workflows.
This development implementation provides lifecycle commands, authenticated HTTP, explicit diagnostic
STDIO, a notification-area application, client registration and official release metadata checks.
Project and asset management, persistent jobs, and sprite sheet and GIF export are available. Image
generation offers an offline placeholder provider and, once enabled by the user, the billed
PixelLab service (single frames).

## Development

Open PowerShell in the repository on Windows. Install Python 3.11+ and uv, then run:

```powershell
uv sync --locked
uv run spriteforge --help
uv run ruff check src tests
uv run pytest -q
```

`uv.lock` fixes direct and transitive dependencies. Initial synchronization downloads packages from
PyPI. Tests use temporary data roots and an available loopback port.

## Start and stop

Run these commands in the same PowerShell session; administrator rights are not required:

```powershell
uv run spriteforge start
uv run spriteforge status
uv run spriteforge stop
```

Successful start/status output has `state: running`; successful stop has `state: stopped`.
The default MCP endpoint is `http://127.0.0.1:8765/mcp`. Repeated start returns the existing PID.
The daemon survives the initiating CLI process.

Start the daemon from your own PowerShell window or the tray app. A daemon started from an AI
client's command tool (for example Claude Code running `spriteforge start`) has been observed to end
without a shutdown log when that client session restarted; run `spriteforge status` and start it again
if it shows `stopped`.

## Notification-area application

```powershell
.\.venv\Scripts\spriteforge-tray.exe
```

`spriteforge-tray.exe` is a Windows GUI-subsystem launcher, so no console window opens
(`uv run spriteforge tray` also works but keeps a console). The daemon itself always runs as a
windowless user process under `pythonw.exe`.

The menu follows the other local MCP products (Itoguruma, Moyai, Kotodama) and is shown in
Japanese or English according to the Windows display language. The lamp at the bottom right of
the icon shows the MCP server state in the same colours as the other trays: green running, amber
starting or stopping, red error, grey stopped (no lamp until the first status check).

| Item | Contents |
|---|---|
| MCP server | Status (PID, endpoint, uptime and jobs while running), Check status, Start, Stop, Restart |
| Open logs / Open data folder / Settings... | Opens the daemon log, data folder or `settings.toml` |
| Start at Windows logon | Check mark toggles automatic start (tray and server) at your Windows logon |
| Updates | Check for updates, Release notes, Download update (enabled when a newer verified MSI is published; it is checked against `SHA256SUMS.txt` and saved, not installed); Install and restart (enabled once a verified package is saved; asks first, stops the server, installs with Windows Installer and starts again). Checks automatically at startup and every `update_check_hours` |
| About SpriteForge | Version and data folder |
| Exit tray / Exit and stop server | Exit tray leaves the daemon running; the other stops it first |

Stop, Restart and "Exit and stop server" ask for confirmation while the daemon is running,
because they disconnect every Codex and Claude Code session using SpriteForge. A second tray
instance only shows a notice and exits.

"Start at Windows logon" adds or removes the Task Scheduler task `SpriteForgeMCP_Logon-<user SID>`,
which runs only at the current user's logon and without administrator rights. It runs
`spriteforge-tray.exe --start-server`, which starts the server if it is stopped, and does not depend
on Explorer: the `Run` registry value used up to 0.1.0.0 was skipped when Explorer failed while
signing in. The tray moves such a value to the task when it starts. The same setting is available as
`spriteforge autostart enable|disable|status`.

## Installer

`packaginguild-msi.ps1` builds a per-user MSI (WiX Toolset 7, no administrator rights) into
`distelease` with `SHA256SUMS.txt`. It installs to `%LOCALAPPDATA%\Programs\SpriteForgeMCP`, turns on
logon start at the first install and starts the tray. Upgrades and uninstall first close the tray and
stop the server; upgrades keep the logon start choice, and uninstall removes the program and its own
logon entry but keeps the data folder.

## Documentation

- [Configuration](CONFIG.md)
- [Commands](COMMANDS.md)
- [MCP connection](MCP_SETUP.md)
- [Dependencies](PACKAGES.md)
- [Security](SECURITY.md)

No Windows Service or elevated operation is introduced. Claude Code and Codex connect to an
already-running HTTP daemon. `configure`/`unconfigure` preserve other client settings and register
HTTP-only entries without a stored token (by default the endpoint URL only; `/mcp` needs no
authentication unless `mcp_auth = "oauth"` is set). `auth-shell` supplies credentials
to a manually opened PowerShell without storing plaintext tokens. See the MCP connection document.
User client entries are registered; a tool call is verified from Claude Code but not yet from Codex.
Do not register a command that launches the daemon from either client.
