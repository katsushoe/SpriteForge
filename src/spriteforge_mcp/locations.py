"""Managed storage locations, kept free of third-party imports for fast entry points."""

import os
from pathlib import Path

SECRET_RELATIVE = Path("secrets") / "local-token.dpapi"


def default_root() -> Path:
    local = os.environ.get("LOCALAPPDATA")
    if not local:
        raise ValueError("LOCALAPPDATA is required; use --data-root for testing")
    return Path(local) / "SpriteForgeMCP"


def resolve_root(root: Path | None) -> Path:
    return (default_root() if root is None else root).resolve()
