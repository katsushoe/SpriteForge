"""Persistent configuration and managed storage paths."""

import json
import os
import tempfile
import tomllib
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from spriteforge_mcp.locations import SECRET_RELATIVE, resolve_root


def atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def write_json(path: Path, value: dict) -> None:
    atomic_write(path, json.dumps(value).encode("utf-8"))


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    port: int = Field(default=8765, ge=1024, le=65535)
    startup_timeout: float = Field(default=60, ge=1, le=120)
    shutdown_timeout: float = Field(default=20, ge=1, le=120)
    max_request_bytes: int = Field(default=1048576, ge=1024, le=16777216)
    tray_poll_seconds: float = Field(default=3, ge=2, le=5)
    update_prereleases: bool = False
    # Hours between the tray's automatic update checks (also run at tray startup); 0 turns both off.
    update_check_hours: int = Field(default=24, ge=0, le=168)
    # none: /mcp accepts loopback requests without credentials (Host/Origin checks still apply).
    # oauth: /mcp requires the local token or a token from the loopback OAuth server.
    mcp_auth: Literal["none", "oauth"] = "none"
    # Billed providers (pixellab) normally need mcp_auth = "oauth". True accepts them without
    # authentication too: any program on this PC can then spend the user's provider credit.
    allow_billed_without_auth: bool = False


class Paths:
    def __init__(self, root: Path | None = None):
        self.root = resolve_root(root)
        self.runtime = self.root / "runtime"
        self.metadata = self.runtime / "daemon.pid"
        self.log = self.runtime / "daemon.log"
        self.settings_file = self.root / "config" / "settings.toml"
        self.secret = self.root / SECRET_RELATIVE
        self.oauth_store = self.root / "secrets" / "oauth-grants.dpapi"

    def initialize(self) -> None:
        for name in ("config", "runtime", "db", "projects", "cache", "output", "secrets"):
            (self.root / name).mkdir(parents=True, exist_ok=True)
        if not self.settings_file.exists():
            defaults = (
                "port = 8765\nstartup_timeout = 60\nshutdown_timeout = 20\n"
                "max_request_bytes = 1048576\ntray_poll_seconds = 3\n"
                "update_prereleases = false\n"
                "update_check_hours = 24\n"
                'mcp_auth = "none"\n'
                "allow_billed_without_auth = false\n"
            )
            atomic_write(self.settings_file, defaults.encode("utf-8"))

    def settings(self) -> Settings:
        if not self.settings_file.exists():
            return Settings()
        with self.settings_file.open("rb") as stream:
            return Settings.model_validate(tomllib.load(stream))

    def managed(self, relative: str) -> Path:
        path = (self.root / relative).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("Path must be inside the managed data root")
        return path
