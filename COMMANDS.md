# Commands

English | [日本語](COMMANDS.ja.md)

Run commands in PowerShell from the repository after `uv sync --locked`.
Prefix every command with `uv run` when using the source checkout.
`--data-root <path>` must precede the subcommand.

| Command | Behavior |
| --- | --- |
| `spriteforge start` | Start a detached user process or report the authenticated existing instance |
| `spriteforge stop` | Request authenticated graceful shutdown; never force-kill by PID |
| `spriteforge restart` | Stop, wait for mutex release, then start |
| `spriteforge status` | Return stopped/running/error and verified runtime information |
| `spriteforge serve` | Run HTTP in the foreground for development |
| `spriteforge stdio` | Explicit standalone MCP over STDIO; never controls the HTTP daemon |
| `spriteforge logs [--lines 50] [--follow]` | Read recent daemon logs or follow appended lines |
| `spriteforge doctor` | Inspect settings/storage/token/port and the database (schema version, quick integrity check; read-only, never creates it); lists the usable image providers and why `pixellab` is unavailable |
| `spriteforge provider status\|set-key\|clear-key [pixellab]` | Show provider readiness, store the PixelLab API token typed at a hidden prompt (encrypted with current-user DPAPI), or delete it |
| `spriteforge tray` | Open the Windows notification-area application (keeps a console) |
| `spriteforge-tray [--data-root <dir>] [--start-server]` | Same tray through a windowless GUI-subsystem launcher; `--start-server` also starts a stopped server (used at logon) |
| `spriteforge autostart enable\|disable\|status` | Add, remove or show the current user's logon start entry (HKCU Run) for the tray and server. `disable --only-this-installation` (used by the uninstaller) removes it only when it starts this installation's tray |
| `spriteforge tray-exit` | Ask the running tray to exit; the server keeps running (used by the installer) |
| `spriteforge update check` | Query official releases; stable channel by default |
| `spriteforge update status` | Show the staged update package after re-checking its SHA-256, and the last install result |
| `spriteforge update configure` | Report the settings path and current prerelease setting |
| `spriteforge update download` | Download a newer MSI from the official release, check it against `SHA256SUMS.txt` and stage it in `<data-root>/updates/` (does not install) |
| `spriteforge update apply` | Stop the server and install the staged MSI after this command exits (Windows Installer shows its progress; the tray starts again afterwards). A running tray is asked to exit first (refused if it does not) |
| `spriteforge --version` | Show the initial development version `0.0.0.0` |
| `spriteforge configure codex\|claude [--dry-run] [--config-path <file>]` | Add an HTTP-only entry, preserving unrelated settings |
| `spriteforge unconfigure codex\|claude [--dry-run] [--config-path <file>]` | Remove only an unchanged entry owned by this installation |
| `spriteforge auth-header` | Print `{"Authorization": "Bearer ..."}`; fails without output if the token is missing |
| `spriteforge-auth-header [--data-root <dir>]` | Same output through a lightweight standard-library-only entry point, for clients that support header helpers. `configure claude` no longer registers it (Claude uses OAuth) |
| `spriteforge auth-shell` | Open an explicitly requested PowerShell with the DPAPI token in that process environment |

Normal command results are JSON on stdout; errors are safe JSON on stderr with exit code 1.
Ctrl+C returns 130. Argument errors return 2. STDIO stdout is reserved for MCP messages.
`logs` prints text and `--version` prints a version string.

Running status includes PID, endpoint, instance ID, uptime, and job counts. `active_jobs` counts
running jobs and `queued_jobs` waiting ones; `jobs_available: false` means the job manager could not
start (see the log). Stopping the server interrupts running jobs; queued jobs continue after restart.
Repeated start adds `already_running: true` and preserves PID. Missing daemon yields `stopped`.
An occupied, unrecognized or unauthenticated endpoint yields `error`; no unrelated process is killed.

`spriteforge start` runs the daemon under `pythonw.exe` (Windows GUI subsystem), so it has no
console or visible window. All tray update commands are under `Updates`; source archives and releases without compatible
packages cannot be downloaded/installed.

Client registration requires that client's executable on PATH; removal also works after the client
has been uninstalled. Dry runs write nothing. Conflicting, malformed or modified entries fail without
overwriting them. Config writes are atomic; a metadata-write failure restores the previous config.
The auth shell requires an existing token, never starts the daemon, and does not persist a user-level
environment variable. Exit the shell to discard its environment. Actual client registration is an
explicit user operation, separate from implementing these commands.
