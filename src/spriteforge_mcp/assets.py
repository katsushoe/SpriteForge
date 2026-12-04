"""Sprite assets: safe import into <project>/assets/source and deterministic analysis.

Imported bytes are kept unchanged (immutable source) under a generated file name; the original
name is metadata only. Every image is fully decoded once on import, after its size, dimensions and
frame count have been checked, so later tools can rely on a recorded asset being decodable.
"""

import base64
import binascii
import hashlib
import io
import re
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path, PureWindowsPath

from PIL import Image, UnidentifiedImageError
from pydantic import BaseModel

from spriteforge_mcp import database
from spriteforge_mcp.config import atomic_write
from spriteforge_mcp.projects import ProjectStore, clean_text, validate_id

ASSET_ID = re.compile(r"^[0-9a-f]{32}$")
NAME_MAX = 255
MAX_FILE_BYTES = 32 * 1024 * 1024
MAX_DIMENSION = 8192
MAX_FRAME_PIXELS = 4096 * 4096
MAX_FRAMES = 512
MAX_TOTAL_PIXELS = 64 * 1024 * 1024
MAX_COLORS = 4096
PALETTE_TOP = 32
FORMATS = {"PNG": "png", "GIF": "gif", "WEBP": "webp", "BMP": "bmp"}


class Asset(BaseModel):
    id: str
    project_id: str
    name: str
    format: str
    width: int
    height: int
    mode: str
    frame_count: int
    byte_size: int
    sha256: str
    created_at: str
    path: str


class AssetList(BaseModel):
    assets: list[Asset]


class PaletteEntry(BaseModel):
    color: str
    count: int


class SpriteAnalysis(BaseModel):
    asset_id: str
    format: str
    width: int
    height: int
    mode: str
    frame_count: int
    frames_analyzed: int
    has_alpha: bool
    opaque_bbox: list[int] | None
    transparent_ratio: float
    semi_transparent_pixels: int
    color_count: int | None
    palette: list[PaletteEntry]


class AssetNotFound(LookupError):
    pass


def validate_asset_id(asset_id: str) -> str:
    if not isinstance(asset_id, str) or not ASSET_ID.fullmatch(asset_id):
        raise ValueError("asset_id must be 32 lowercase hexadecimal characters")
    return asset_id


def local_file(path: str) -> Path:
    """Resolve a caller-supplied absolute path to an existing regular file on a local drive.

    UNC and device paths are refused: opening \\\\host\\share would send the user's Windows
    credentials to that host.
    """
    if not isinstance(path, str) or not path.strip():
        raise ValueError("path must not be empty")
    text = path.strip()
    windows = PureWindowsPath(text)
    if text.startswith(("\\\\", "//")) or not windows.drive or not windows.is_absolute():
        raise ValueError("path must be an absolute path on a local drive (for example C:\\...)")
    try:
        resolved = Path(text).resolve(strict=True)
    except (OSError, RuntimeError) as error:
        raise ValueError("path does not exist or cannot be opened") from error
    if str(resolved).startswith("\\\\") or not resolved.is_file():
        raise ValueError("path must name a regular file on a local drive")
    return resolved


def read_limited(path: Path) -> bytes:
    with path.open("rb") as stream:
        data = stream.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        raise ValueError(f"image file must be at most {MAX_FILE_BYTES} bytes")
    return data


def decode_base64(text: str) -> bytes:
    if len(text) > (MAX_FILE_BYTES // 3 + 1) * 4:
        raise ValueError(f"image data must be at most {MAX_FILE_BYTES} bytes")
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("data_base64 is not valid Base64") from error


def verify_image(data: bytes) -> tuple[str, int, int, str, int]:
    """Return (format, width, height, mode, frames) after a bounded full decode."""
    if not data:
        raise ValueError("image data is empty")
    try:
        with Image.open(io.BytesIO(data)) as image:
            if image.format not in FORMATS:
                raise ValueError(f"unsupported image format; use one of {', '.join(FORMATS)}")
            width, height = image.size
            frames = getattr(image, "n_frames", 1)
            if width < 1 or height < 1 or max(width, height) > MAX_DIMENSION:
                raise ValueError(f"image width and height must be 1..{MAX_DIMENSION} pixels")
            if width * height > MAX_FRAME_PIXELS:
                raise ValueError(f"image must have at most {MAX_FRAME_PIXELS} pixels per frame")
            if frames > MAX_FRAMES or frames * width * height > MAX_TOTAL_PIXELS:
                raise ValueError(f"image must have at most {MAX_FRAMES} frames")
            mode = image.mode
            for index in range(frames):
                image.seek(index)
                image.load()
            return image.format, width, height, mode, frames
    except ValueError:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, EOFError, Image.DecompressionBombError):
        raise ValueError("data is not a decodable image") from None


def analyze_image(path: Path, asset_id: str) -> SpriteAnalysis:
    """Deterministic metrics of the first frame; animation frames are inspected separately."""
    with Image.open(path) as image:
        frame_count = getattr(image, "n_frames", 1)
        image.seek(0)
        has_alpha = image.mode in ("RGBA", "LA", "PA") or "transparency" in image.info
        rgba = image.convert("RGBA")
        width, height = image.size
        mode, fmt = image.mode, image.format
    alpha = rgba.getchannel("A")
    histogram = alpha.histogram()
    total = width * height
    bbox = alpha.getbbox()
    colors = rgba.getcolors(maxcolors=MAX_COLORS)
    visible = None if colors is None else [(n, c) for n, c in colors if c[3] > 0]
    palette = [] if visible is None else sorted(visible, key=lambda item: (-item[0], item[1]))
    return SpriteAnalysis(
        asset_id=asset_id,
        format=fmt,
        width=width,
        height=height,
        mode=mode,
        frame_count=frame_count,
        frames_analyzed=1,
        has_alpha=has_alpha,
        opaque_bbox=list(bbox) if bbox else None,
        transparent_ratio=round(histogram[0] / total, 6),
        semi_transparent_pixels=total - histogram[0] - histogram[255],
        color_count=None if visible is None else len(visible),
        palette=[
            PaletteEntry(color="#{:02x}{:02x}{:02x}{:02x}".format(*color), count=count)
            for count, color in palette[:PALETTE_TOP]
        ],
    )


class AssetStore:
    def __init__(self, projects: ProjectStore, clock=lambda: datetime.now(UTC)):
        self.projects = projects
        self.clock = clock

    def source_folder(self, project_id: str) -> Path:
        return self.projects.folder(project_id) / "assets" / "source"

    def to_model(self, row) -> Asset:
        values = dict(row)
        file_name = values.pop("file_name")
        return Asset(**values, path=str(self.source_folder(row["project_id"]) / file_name))

    def load(
        self,
        project_id: str,
        path: str | None = None,
        data_base64: str | None = None,
        name: str | None = None,
    ) -> Asset:
        validate_id(project_id)
        if (path is None) == (data_base64 is None):
            raise ValueError("give exactly one of path or data_base64")
        self.projects.get(project_id)
        if path is not None:
            source = local_file(path)
            data = read_limited(source)
            default_name = source.name
        else:
            data = decode_base64(data_base64)
            default_name = None
        return self.add(project_id, data, name, default_name)

    def add(
        self, project_id: str, data: bytes, name: str | None, default_name: str | None = None
    ) -> Asset:
        """Verify and record image bytes; identical bytes in a project return the existing asset."""
        fmt, width, height, mode, frames = verify_image(data)
        extension = FORMATS[fmt]
        label = clean_text(
            name if name is not None else default_name or f"sprite.{extension}",
            NAME_MAX,
            "name",
            required=True,
        )
        digest = hashlib.sha256(data).hexdigest()
        with database.connect(self.projects.paths.root) as connection:
            existing = connection.execute(
                "SELECT * FROM assets WHERE project_id = ? AND sha256 = ?", (project_id, digest)
            ).fetchone()
            if existing is not None:
                return self.to_model(existing)
            asset_id = uuid.uuid4().hex
            file_name = f"{asset_id}.{extension}"
            target = self.source_folder(project_id) / file_name
            now = self.clock().isoformat(timespec="seconds")
            try:
                atomic_write(target, data)
                with database.transaction(connection):
                    connection.execute(
                        "INSERT INTO assets (id, project_id, name, file_name, format, width,"
                        " height, mode, frame_count, byte_size, sha256, created_at)"
                        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (asset_id, project_id, label, file_name, fmt, width, height, mode,
                         frames, len(data), digest, now),
                    )
            except sqlite3.IntegrityError:
                # The same bytes were imported concurrently: keep the first record.
                target.unlink(missing_ok=True)
                asset_id = connection.execute(
                    "SELECT id FROM assets WHERE project_id = ? AND sha256 = ?",
                    (project_id, digest),
                ).fetchone()["id"]
            except BaseException:
                target.unlink(missing_ok=True)
                raise
            row = connection.execute("SELECT * FROM assets WHERE id = ?", (asset_id,)).fetchone()
        return self.to_model(row)

    def list(self, project_id: str) -> list[Asset]:
        self.projects.get(project_id)
        with database.connect(self.projects.paths.root) as connection:
            rows = connection.execute(
                "SELECT * FROM assets WHERE project_id = ? ORDER BY created_at, id", (project_id,)
            ).fetchall()
        return [self.to_model(row) for row in rows]

    def get(self, project_id: str, asset_id: str) -> Asset:
        validate_id(project_id)
        validate_asset_id(asset_id)
        with database.connect(self.projects.paths.root) as connection:
            row = connection.execute(
                "SELECT * FROM assets WHERE id = ? AND project_id = ?", (asset_id, project_id)
            ).fetchone()
        if row is None:
            raise AssetNotFound(f"Asset {asset_id} was not found in project {project_id}")
        return self.to_model(row)

    def analyze(self, project_id: str, asset_id: str) -> SpriteAnalysis:
        asset = self.get(project_id, asset_id)
        return analyze_image(Path(asset.path), asset.id)

