"""Official release metadata, and verified download (staging) of the Windows MSI package.

Only the fixed official repository is consulted. A package is staged only when it is named
exactly as expected, was served from the release's own download URL (redirects are followed only
to GitHub's release storage over HTTPS), stays under the size limit, and matches the SHA-256 in
the release's `SHA256SUMS.txt`. Installing a staged package is not implemented yet: it needs the
MSI installer, which is not built.
"""

import hashlib
import json
import platform
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import httpx
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel

from spriteforge_mcp import __version__
from spriteforge_mcp.config import Paths, write_json

REPOSITORY = "https://github.com/katsushoe/SpriteForge"
RELEASES_API = "https://api.github.com/repos/katsushoe/SpriteForge/releases"
METADATA_LIMIT = 2_000_000
MANIFEST_NAME = "SHA256SUMS.txt"
MANIFEST_LIMIT = 64 * 1024
PACKAGE_LIMIT = 300 * 1024 * 1024
MAX_REDIRECTS = 5
# Release assets redirect from github.com to GitHub's storage hosts.
DOWNLOAD_HOSTS = {
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
}
MANIFEST_LINE = re.compile(r"^([0-9a-fA-F]{64})[ \t]+\*?(\S+)$")


def package_name(version: str) -> str:
    return f"SpriteForge-{version}-windows-x64.msi"


class ReleaseInfo(BaseModel):
    version: str
    name: str
    published_at: str | None
    prerelease: bool
    notes: str
    notes_url: str
    classification: str
    newer: bool
    package_name: str | None = None
    message: str
    download_available: bool = False
    apply_available: bool = False


def classify_release(release: dict, current: str = __version__) -> ReleaseInfo:
    tag = release["tag_name"]
    version = Version(tag.removeprefix("v"))
    name = package_name(tag.removeprefix("v"))
    assets = release.get("assets", [])

    def official_asset(asset: dict) -> bool:
        url = asset.get("browser_download_url", "")
        prefix = f"{REPOSITORY}/releases/download/{tag}/"
        return url.startswith(prefix) and url == prefix + asset.get("name", "")

    compatible = platform.system() == "Windows" and platform.machine().lower() in (
        "amd64",
        "x86_64",
    )
    package = next((a for a in assets if a.get("name") == name and official_asset(a)), None)
    manifest = next(
        (a for a in assets if a.get("name") == MANIFEST_NAME and official_asset(a)), None
    )
    if not package or not compatible:
        classification = "metadata_only"
        message = (
            f"Release {tag} is available as release information, "
            "but it does not contain an installable package."
        )
    elif not manifest:
        classification = "unverified_package"
        message = "An update package exists, but its SHA-256 manifest is missing."
    else:
        classification = "package_available"
        message = (
            "An update package is available and can be downloaded and verified; "
            "installing it is not implemented yet."
        )
    newer = version > Version(current)
    return ReleaseInfo(
        version=tag,
        name=release.get("name") or tag,
        published_at=release.get("published_at"),
        prerelease=bool(release.get("prerelease")),
        notes=release.get("body") or "",
        notes_url=f"{REPOSITORY}/releases",
        classification=classification,
        newer=newer,
        package_name=name if package and compatible else None,
        message=message,
        download_available=classification == "package_available" and newer,
    )


def check_updates(*, prereleases: bool = False) -> dict:
    release = latest_release(prereleases)
    if release is None:
        return {"state": "no_release", "message": "No matching published release found"}
    return {"state": "checked", **classify_release(release).model_dump()}


def latest_release(prereleases: bool) -> dict | None:
    with httpx.Client(timeout=10, follow_redirects=False) as client:
        with client.stream(
            "GET",
            RELEASES_API,
            headers={
                "Accept": "application/vnd.github+json",
                "User-Agent": "SpriteForge-MCP",
            },
            params={"per_page": 100},
        ) as response:
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > METADATA_LIMIT:
                    raise ValueError("Release metadata exceeds the size limit")
    releases = json.loads(data)
    candidates = []
    for release in releases:
        if release.get("draft") or (release.get("prerelease") and not prereleases):
            continue
        try:
            version = Version(release["tag_name"].removeprefix("v"))
        except (InvalidVersion, KeyError):
            continue
        if version.is_prerelease and not prereleases:
            continue
        candidates.append((version, release))
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[0])[1]


class UpdateError(Exception):
    """Download or verification failed; the message is safe to show and nothing was staged."""


def updates_dir(paths: Paths) -> Path:
    return paths.root / "updates"


def staged_record(paths: Paths) -> Path:
    return updates_dir(paths) / "staged.json"


def fetch(client: httpx.Client, url: str, limit: int, sink) -> None:
    """GET an official asset URL, following redirects only to GitHub release storage."""
    for _ in range(MAX_REDIRECTS + 1):
        parsed = urlparse(url)
        if parsed.scheme != "https" or parsed.hostname not in DOWNLOAD_HOSTS:
            raise UpdateError("the download was redirected to an untrusted location")
        with client.stream("GET", url, headers={"User-Agent": "SpriteForge-MCP"}) as response:
            if response.is_redirect:
                url = str(response.url.join(response.headers.get("location", "")))
                continue
            if response.status_code != 200:
                raise UpdateError(f"the download failed with HTTP {response.status_code}")
            declared = response.headers.get("content-length")
            if declared and declared.isdigit() and int(declared) > limit:
                raise UpdateError("the download exceeds the size limit")
            received = 0
            for chunk in response.iter_bytes():
                received += len(chunk)
                if received > limit:
                    raise UpdateError("the download exceeds the size limit")
                sink(chunk)
            return
    raise UpdateError("the download was redirected too many times")


def manifest_digest(text: str, name: str) -> str:
    digests = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        match = MANIFEST_LINE.match(line)
        if not match:
            raise UpdateError(f"{MANIFEST_NAME} is malformed")
        digests.setdefault(match.group(2), set()).add(match.group(1).lower())
    found = digests.get(name, set())
    if len(found) != 1:
        raise UpdateError(f"{MANIFEST_NAME} has no single SHA-256 for {name}")
    return found.pop()


def file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def download_update(paths: Paths, *, prereleases: bool = False) -> dict:
    """Download the newest compatible package, verify it and stage it for a later install."""
    release = latest_release(prereleases)
    if release is None:
        return {"state": "no_release", "message": "No matching published release found"}
    info = classify_release(release)
    if not info.newer:
        return {"state": "up_to_date", "version": info.version, "message": "No newer release"}
    if not info.download_available or info.package_name is None:
        return {"state": info.classification, "version": info.version, "message": info.message}
    assets = {a.get("name"): a for a in release.get("assets", [])}
    manifest_url = assets[MANIFEST_NAME]["browser_download_url"]
    package_url = assets[info.package_name]["browser_download_url"]
    target_dir = updates_dir(paths)
    target_dir.mkdir(parents=True, exist_ok=True)
    partial = target_dir / f"{info.package_name}.partial"
    try:
        with httpx.Client(timeout=httpx.Timeout(60, connect=15), follow_redirects=False) as client:
            manifest = bytearray()
            fetch(client, manifest_url, MANIFEST_LIMIT, manifest.extend)
            try:
                expected = manifest_digest(manifest.decode("utf-8"), info.package_name)
            except UnicodeDecodeError:
                raise UpdateError(f"{MANIFEST_NAME} is not UTF-8 text") from None
            digest = hashlib.sha256()
            with partial.open("wb") as stream:

                def write(chunk: bytes) -> None:
                    digest.update(chunk)
                    stream.write(chunk)

                fetch(client, package_url, PACKAGE_LIMIT, write)
        if digest.hexdigest() != expected:
            raise UpdateError("the package does not match its SHA-256 in the manifest")
        # Only the newest verified package is kept.
        for old in target_dir.glob("*.msi"):
            old.unlink()
        final = target_dir / info.package_name
        partial.replace(final)
    except httpx.HTTPError:
        raise UpdateError("the update could not be downloaded; check the network") from None
    finally:
        partial.unlink(missing_ok=True)
    record = {
        "version": info.version,
        "package": info.package_name,
        "sha256": expected,
        "size": final.stat().st_size,
        "staged_at": time.time(),
    }
    write_json(staged_record(paths), record)
    return {"state": "staged", **record, "path": str(final), "apply_available": False}


def staged_status(paths: Paths) -> dict:
    """Report the staged package after checking it still matches its recorded SHA-256."""
    record_path = staged_record(paths)
    if not record_path.exists():
        return {"state": "not_staged", "apply_available": False}
    try:
        record = json.loads(record_path.read_text(encoding="utf-8"))
        package = updates_dir(paths) / Path(record["package"]).name
        intact = package.is_file() and file_digest(package) == record["sha256"]
    except (OSError, ValueError, KeyError, TypeError):
        return {"state": "invalid", "apply_available": False,
                "message": "The staged update record is unreadable; download the update again"}
    if not intact:
        return {"state": "invalid", "version": record.get("version"), "apply_available": False,
                "message": "The staged package is missing or changed; download it again"}
    newer = Version(str(record["version"]).removeprefix("v")) > Version(__version__)
    return {
        "state": "staged" if newer else "obsolete",
        **record,
        "path": str(package),
        "apply_available": False,
        "message": "Installing a staged update is not implemented yet (it needs the MSI installer)",
    }
