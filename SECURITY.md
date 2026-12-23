# Security

SpriteForge runs in the logged-in user's Windows session. No Windows Service, elevated task,
administrator privilege, installation, or machine-wide startup registration is introduced. Optional
logon start uses one Task Scheduler task that runs only at the current user's logon, with that
user's normal (non-elevated) rights, toggled by the user (tray menu or `spriteforge autostart`).

HTTP binds only to `127.0.0.1`. Host headers are validated and browser Origin requests are rejected,
except a POST to the OAuth consent page from the daemon's own origin. Status/control requests require
the constant-time-checked local bearer token. With the default `mcp_auth = "none"`, `/mcp` requires
no credentials, so any program on this PC that can reach `127.0.0.1` - including other Windows users'
programs - can call SpriteForge tools; the Host/Origin checks still block browser-originated and
DNS-rebinding requests. Set `mcp_auth = "oauth"` before relying on tools that write files or use
paid providers. In `oauth` mode `/mcp` accepts the local token or an OAuth access token.
The local token is encrypted at rest with current-user Windows DPAPI and is never passed in CLI arguments.

In `oauth` mode the daemon is a loopback OAuth 2.1 authorization server for its own MCP endpoint (dynamic client
registration, authorization code with PKCE S256, refresh-token rotation, revocation, one scope).
Only `http://localhost` / `http://127.0.0.1` redirect URIs can be registered. Each client must be
approved by the signed-in user on the daemon's consent page, which forbids framing and uses a
per-request CSRF value. OAuth tokens never authorize `/status` or `/control/stop`. Access tokens
expire after 1 hour and refresh tokens after 30 days. Grants are stored only as SHA-256 digests,
together with client registrations, in a current-user DPAPI file (`secrets/oauth-grants.dpapi`).
Health information is non-secret. Status verifies instance metadata and the process executable,
command line, owner and Windows session. A stale PID does not authorize killing any process.

`load_sprite` may read any image file the signed-in user can read when given a local path. In the
default `mcp_auth = "none"` mode this also applies to requests from other Windows users' programs
on this PC: they can make SpriteForge import the user's image files and read their analysis
(size, bounding box, colors). This was accepted by the user on 2026-12-04; set `mcp_auth = "oauth"`
to limit tool calls to authenticated clients. UNC (`\host\share`) and device paths are refused so
that a request cannot make Windows send the user's credentials to another host. Imported images
are size-, dimension-, pixel- and frame-limited before decoding.

The `pixellab` provider sends the prompt, size and seed to `https://api.pixellab.ai` and is billed
to the user's PixelLab account. It is refused (when queued and again when the job runs) unless
`mcp_auth = "oauth"` (or the user set `allow_billed_without_auth = true`) and the user stored a PixelLab API token with
`spriteforge provider set-key pixellab`. The token is typed at a hidden prompt, encrypted with
current-user DPAPI (`secrets/pixellab-token.dpapi`), sent only in the Authorization header of that
HTTPS request (no proxy environment, no redirects), and never logged or stored in jobs. PixelLab's
terms allow it to keep inputs and outputs for debugging and quality improvement. Responses are
size-limited and must decode as a PNG of the requested size.

`allow_billed_without_auth = true` (default `false`) accepts `pixellab` while `mcp_auth = "none"`.
Then any program on this PC that can reach `127.0.0.1`, including other Windows users' programs, can
queue billed generations with the stored token (the token itself is still never returned). Turn it
on only on a PC whose other users and programs you trust, and watch the PixelLab usage. The setting
was added at the user's request on 2026-12-08 so that Codex Desktop, which can send the token only
from an environment variable it does not receive, can keep the unauthenticated connection.

Request bodies are bounded, managed paths are resolved under the data root, and logs redact bearer
tokens and the runtime token including formatted exceptions. Same-user programs are within the
Windows user trust boundary; DPAPI is not a defense against malicious code running as that user.

Release discovery is fixed to the official GitHub repository. Only explicit compatible Windows
package assets can be classified as packages; source archives are not installers. A matching
SHA-256 manifest is required even to identify a future package as ready for verification.
`spriteforge update download` (and the tray's "Download update") fetches only a newer release's
`SpriteForge-<version>-windows-x64.msi` and `SHA256SUMS.txt`, from the release's own
`/releases/download/<tag>/` URLs; redirects are followed manually (at most 5, HTTPS only, to
`github.com` or GitHub's release storage hosts), the manifest is limited to 64 KiB and the package
to 300 MiB. The package is hashed while it is written to a `.partial` file and is moved into
`<data-root>/updates/` only when the hash matches the single manifest entry for that name; otherwise
nothing is kept. `update status` re-hashes the staged file. The SHA-256 manifest comes from the same
release, so it detects corruption and substitution in transit or on disk, not a compromised
release; signature checks are later work. Downloading executes and installs nothing.

`spriteforge update apply` (and the tray's "Install and restart", after a confirmation) installs
only a staged package whose SHA-256 still matches: it stops the daemon (running jobs become
`interrupted`), writes a fixed PowerShell helper to `<data-root>/updates/apply-update.ps1` and starts
it detached. The helper waits for the calling process to exit, hashes the MSI again, runs
`%SystemRoot%\System32\msiexec.exe /i <msi> /passive /norestart` with a verbose log
(`apply-msiexec.log`), records the outcome in `apply-result.json`, and starts the tray with
`--start-server`. Windows Installer rolls a failed or cancelled installation back, so the previous
version starts again and the tray reports the failure once. The CLI refuses while a tray is running,
because the tray's files would be in use. The tray checks for updates at startup and every
`update_check_hours` (24 by default) and only notifies; it never downloads or installs on its own.
Metadata-only releases do not modify installation files or stop the daemon.

Client registration stores no token: by default both clients get only the endpoint URL. In `oauth`
mode Codex gets an environment-variable reference and Claude obtains and keeps its own OAuth token
after the user's consent. The optional
`spriteforge-auth-header` command prints the DPAPI-decrypted header to its caller only. An explicitly invoked auth-shell
passes the DPAPI-decrypted token in its child environment without changing registry/user environment
settings, arguments or output. Other processes running as the same Windows user remain trusted.
Ownership metadata prevents unconfigure from deleting modified or unowned settings. Actual client
configuration changes require an explicit user operation; tests use temporary files.

This is a development build. Desktop client credential provisioning, image import limits, persistent job
recovery, signed update verification, rollback and MSI packaging remain later work.
