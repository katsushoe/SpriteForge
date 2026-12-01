# MCP connection

English | [日本語](MCP_SETUP.ja.md)

## Runtime contract

The user starts the daemon through the CLI or tray. Claude Code and Codex only connect to
`http://127.0.0.1:8765/mcp` using Streamable HTTP. Do not register a command or STDIO child process
for normal use. Closing an AI client must not stop the daemon.

HTTP authentication uses a local bearer token stored with Windows DPAPI and the daemon's own
loopback OAuth server. `/health` and the OAuth metadata, registration and consent endpoints are
public; `/mcp` accepts the local token or an OAuth access token; `/status` and `/control/stop`
accept the local token only. No lifecycle tool is exposed over MCP.
The initial shared HTTP/STDIO registry contains the read-only `get_version` tool only.

## Client readiness

As of 2026-11-28, the user-scoped entries in `~/.claude.json` and `~/.codex/config.toml` are registered
with matching ownership metadata. `configure`/`unconfigure` support user-scoped HTTP registrations, preserving unrelated settings.
The Codex default is `$CODEX_HOME/config.toml` or `~/.codex/config.toml`; Claude defaults to
`~/.claude.json` (or `.claude.json` in `CLAUDE_CONFIG_DIR`). `--config-path` explicitly overrides it.
With the token in the child environment, `claude mcp get spriteforge-mcp` reports `Connected`;
without it, the daemon rejects the request with HTTP 401. `codex mcp get` shows the registered
Streamable HTTP entry. On 2026-11-29 a Claude Code (desktop) session called `get_version` successfully;
a tool call from Codex remains unverified. Do not copy the encrypted token file into settings or publish a token.

Codex references `SPRITEFORGE_MCP_TOKEN` through `bearer_token_env_var`. Claude registers only the
endpoint URL and authenticates with OAuth. The first time, choose "Authenticate" for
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
