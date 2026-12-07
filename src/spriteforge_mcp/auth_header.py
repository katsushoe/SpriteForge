"""Fast entry point for Claude's headersHelper.

Claude runs this at every connection and gives up after its connect timeout, so it must not
import pydantic, tomlkit, MCP or the full CLI. Only the standard library and the
dependency-free locations/dpapi modules are used.
"""

import json
import sys
from pathlib import Path

from spriteforge_mcp.dpapi import protect
from spriteforge_mcp.locations import SECRET_RELATIVE, resolve_root


def authorization_header(root: Path | None) -> dict:
    """Headers for Claude's headersHelper: decrypted only for the current Windows user."""
    secret = resolve_root(root) / SECRET_RELATIVE
    if not secret.exists():
        raise FileNotFoundError("Local token is missing; start the daemon once first")
    token = protect(secret.read_bytes(), decrypt=True).decode("ascii")
    return {"Authorization": f"Bearer {token}"}


def parse_root(argv: list[str]) -> Path | None:
    if not argv:
        return None
    if len(argv) == 2 and argv[0] == "--data-root" and argv[1]:
        return Path(argv[1])
    raise ValueError("Usage: spriteforge-auth-header [--data-root PATH]")


def main(argv: list[str] | None = None) -> int:
    try:
        header = authorization_header(parse_root(sys.argv[1:] if argv is None else argv))
    except Exception as error:
        # Never echo exception text: it may contain paths; stdout stays empty on failure.
        print(
            json.dumps({"error": type(error).__name__, "message": "Cannot read the local token"}),
            file=sys.stderr,
        )
        return 1
    print(json.dumps(header))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
