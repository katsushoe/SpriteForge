# MCP connection

English | [日本語](MCP_SETUP.ja.md)

## Runtime contract

The user starts the daemon through the CLI or tray. Claude Code and Codex only connect to
`http://127.0.0.1:8765/mcp` using Streamable HTTP. Do not register a command or STDIO child process
for normal use. Closing an AI client must not stop the daemon.

By default (`mcp_auth = "none"` in `settings.toml`) `/mcp` needs no credentials: any loopback
request that passes the Host/Origin checks is accepted. `/health` is public; `/status` and
`/control/stop` always require the local bearer token stored with Windows DPAPI. With
`mcp_auth = "oauth"`, `/mcp` instead requires the local token or a token from the daemon's own
loopback OAuth server, whose metadata, registration and consent endpoints are then public. No lifecycle tool is exposed over MCP.
The shared HTTP/STDIO registry contains `get_version`, the project tools `create_project`,
`list_projects` and `get_project` (projects are stored in `<data-root>/db/spriteforge.sqlite3`
and `<data-root>/projects/<project-id>/`) and the asset tools:

- `load_sprite`: imports a PNG, GIF, WebP or BMP image unchanged into
  `<project>/assets/source/`. Give exactly one of `path` (absolute path on a local drive; network
  and device paths are refused) or `data_base64` (limited by `max_request_bytes`, 1 MiB by
  default). Limits: 32 MiB per file, 8192 pixels per side, 16,777,216 pixels per frame, 512 frames.
  Every frame is decoded once on import; identical bytes in the same project return the existing asset.
- `list_assets`: the project's assets, oldest first.
- `analyze_sprite`: first-frame size, mode, alpha, opaque bounding box, transparent ratio,
  semi-transparent pixel count, color count (null above 4096) and up to 32 most used colors.

Generation tool:

- `generate_sprite`: queues a `generate_sprite` job that draws a pixel-art sprite and adds it to the
  project as an asset (a PNG; with more than one frame an animated PNG). `prompt` is one line of up
  to 1000 characters; 8..256 pixels per side; 1..16 frames with `frame_duration_ms` 20..1000;
  `seed` 0..2147483647 (chosen and stored in the job when omitted, so `retry_job` renders the same
  image). Providers: `mock` (default; offline, deterministic placeholder art, a symmetric figure
  drawn from the seed and prompt) and `pixellab` ([PixelLab](https://www.pixellab.ai) pixel-art
  service, `POST /v2/create-image-pixflux` with a transparent background). `pixellab` is billed to
  the user's PixelLab account and sends the prompt to PixelLab, so it is refused unless
  `mcp_auth = "oauth"` (or `allow_billed_without_auth = true`) and a token was stored with
  `spriteforge provider set-key pixellab`. It
  makes one frame per job, at least 16 pixels per side and a 32x32 area. On success the job result holds `asset_id`, `provider`, `seed`,
  `width`, `height` and `frames`; identical output in the same project returns the existing asset.

Export tools (files are written to `<project>/assets/exports/`; repeating an export returns the same
files):

- `export_spritesheet`: 1..64 assets as one transparent PNG plus a JSON file with every frame's
  position and duration (Aseprite array layout). Options: `columns`, `padding` (0..64), `scale`
  (1..16, no smoothing). Limit: 8192 pixels per side, 16,777,216 in total.
- `export_gif`: one asset as a looping GIF, optionally scaled. Up to 255 colors per frame; alpha below
  128 becomes transparent.
- `inspect_frames`: checks every frame of an asset (read-only). Per frame: duration, visible-pixel
  bounding box, opaque and semi-transparent pixel counts, color count, colors new compared with the
  first non-empty frame, `duplicate_of`, and `anchor_dx`/`baseline_dy` (distance of the horizontal
  center and bottom edge from the median of all frames). `issues` lists `empty_frame`,
  `duplicate_frame`, `anchor_drift`, `baseline_drift` (beyond `tolerance_px`, 0..64, default 1),
  `palette_drift` and `semi_transparency`. Pixel metrics only: they cannot tell whether frames show
  the same character.

Job tools:

- `get_job`, `list_jobs`: state, progress, result and error. States are `queued`, `running`,
  `succeeded`, `failed`, `cancel_requested`, `cancelled` and `interrupted` (the server stopped).
- `cancel_job`: cancels a queued job at once; a running job stops at its next checkpoint.
- `retry_job`: queues a failed, cancelled or interrupted job again as a new job.

Jobs run only in the HTTP daemon. STDIO mode can inspect, cancel and retry them.

Every tool has a CLI command with the same behavior (for example `spriteforge project list`,
`spriteforge generate`); see [Commands](COMMANDS.md).

## Client readiness

As of 2026-11-28, the user-scoped entries in `~/.claude.json` and `~/.codex/config.toml` are registered
with matching ownership metadata. `configure`/`unconfigure` support user-scoped HTTP registrations, preserving unrelated settings.
The Codex default is `$CODEX_HOME/config.toml` or `~/.codex/config.toml`; Claude defaults to
`~/.claude.json` (or `.claude.json` in `CLAUDE_CONFIG_DIR`). `--config-path` explicitly overrides it.
`codex mcp get` shows the registered
Streamable HTTP entry. Claude Code (desktop, 2026-11-29 and 2026-12-04) and Codex (`codex exec`,
2026-12-04) called `get_version` successfully. Do not copy the encrypted token file into settings or publish a token.

Both clients register only the endpoint URL in the default mode; nothing has to be authorized.
Re-run `spriteforge configure codex` (and `configure claude`) after changing `mcp_auth` so the
registrations match. In `oauth` mode Codex references `SPRITEFORGE_MCP_TOKEN` through
`bearer_token_env_var`, and Claude authenticates with OAuth: the first time, choose "Authenticate" for
`spriteforge-mcp` in Claude Code's `/mcp` screen; the browser opens SpriteForge's consent page, and
you select "許可" (Allow) after confirming you started the connection. Claude then stores and refreshes
its token, so nothing is launched per connection. The actual token is never written to these files.
Re-run `spriteforge configure claude` if you registered with an earlier (`headersHelper`) version:
that version launched `spriteforge-auth-header` at every connection, Claude stops it after 10
seconds, and busy machines starting several sessions at once failed with
"Dynamic Client Registration rejected (HTTP 401)". If you deny consent or do not finish within
10 minutes, start authentication again from `/mcp`.
TOML comments and other client entries are retained; changed or unowned conflicting entries are refused.
Ownership metadata lives in `<data-root>/config/client-registrations.json`. Use the same data root for
registration and removal; removal refuses to delete entries without matching ownership metadata.

For a development CLI session, `spriteforge auth-shell` opens a foreground PowerShell inheriting the
token decrypted from DPAPI. Launch either client manually in that shell. It only provides credentials:
the daemon must already be running and is never started by a client. The token is not stored in the
Windows user environment or included in process arguments. Close the shell to end this credential
session. An already-running desktop client does not inherit a newly opened shell's environment;
desktop provisioning and interactive client validation remain unverified.

Format references: [Codex MCP configuration](https://learn.chatgpt.com/docs/extend/mcp) and
[Claude Code MCP configuration](https://code.claude.com/docs/en/mcp).

SDK integration tests exercise initialize, tool discovery, structured version output and invalid-tool
errors using two concurrent clients. This is not a claim of validation inside either AI application.

## Troubleshooting

Use `uv run spriteforge status`, `uv run spriteforge doctor` and `uv run spriteforge logs` in
PowerShell from the repository. `running` reports the verified daemon PID and endpoint.
`stopped` means start the daemon explicitly. `error` means inspect logs/configuration; the CLI
does not kill the process occupying the port.

For protocol diagnostics only, manually run `uv run spriteforge stdio`. This does not start or
stop HTTP. Its stdout is reserved for MCP protocol messages; logs go to stderr and the log file.
