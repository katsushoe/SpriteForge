"""Sprite sheet and GIF exports, written to <project>/assets/exports.

File names are derived from the content: repeating an export returns the same files, and an export
never overwrites a different one. The decoded size is checked before any image is opened.
"""

import hashlib
import io
import json
import math
from pathlib import Path

from PIL import Image
from pydantic import BaseModel

from spriteforge_mcp import __version__
from spriteforge_mcp.assets import MAX_DIMENSION, MAX_FRAME_PIXELS, Asset, AssetStore
from spriteforge_mcp.config import atomic_write

MAX_ASSETS = 64
MAX_SCALE = 16
MAX_PADDING = 64
DEFAULT_DURATION_MS = 100
GIF_MIN_DURATION_MS = 20  # browsers slow shorter frames down to 100 ms
CLEAR = 255  # palette index of transparent GIF pixels


class Export(BaseModel):
    path: str
    metadata_path: str | None = None
    width: int
    height: int
    frame_count: int
    byte_size: int


def check_range(value: int, low: int, high: int, field: str) -> None:
    if not low <= value <= high:
        raise ValueError(f"{field} must be {low}..{high}")


def read_frames(path: Path, scale: int) -> list[tuple[Image.Image, int]]:
    """Every frame as RGBA with its duration in milliseconds."""
    frames = []
    with Image.open(path) as image:
        for index in range(getattr(image, "n_frames", 1)):
            image.seek(index)
            frame = image.convert("RGBA")
            if scale > 1:
                size = (frame.width * scale, frame.height * scale)
                frame = frame.resize(size, Image.Resampling.NEAREST)
            duration = round(image.info.get("duration") or DEFAULT_DURATION_MS)
            frames.append((frame, duration))
    return frames


def gif_frame(frame: Image.Image) -> Image.Image:
    """Up to 255 colors plus one transparent index; GIF has no partial transparency."""
    hidden = frame.getchannel("A").point(lambda alpha: 255 if alpha < 128 else 0)
    result = frame.convert("RGB").quantize(
        CLEAR, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
    )
    palette = result.getpalette()
    result.putpalette(palette + [0] * (768 - len(palette)))
    result.paste(CLEAR, mask=hidden)
    return result


class Exporter:
    def __init__(self, assets: AssetStore):
        self.assets = assets

    def target(self, project_id: str, digest: str, extension: str) -> Path:
        folder = self.assets.projects.folder(project_id) / "assets" / "exports"
        return folder / f"{digest[:32]}.{extension}"

    def spritesheet(
        self,
        project_id: str,
        asset_ids: list[str],
        columns: int | None = None,
        padding: int = 0,
        scale: int = 1,
    ) -> Export:
        check_range(len(asset_ids), 1, MAX_ASSETS, "the number of asset_ids")
        check_range(padding, 0, MAX_PADDING, "padding")
        check_range(scale, 1, MAX_SCALE, "scale")
        assets = [self.assets.get(project_id, asset_id) for asset_id in asset_ids]
        count = sum(asset.frame_count for asset in assets)
        if columns is None:
            longest = max(asset.frame_count for asset in assets)
            columns = longest if longest > 1 else math.ceil(math.sqrt(count))
        check_range(columns, 1, MAX_DIMENSION, "columns")
        columns = min(columns, count)
        rows = math.ceil(count / columns)
        step_x = max(asset.width for asset in assets) * scale + padding
        step_y = max(asset.height for asset in assets) * scale + padding
        width, height = columns * step_x - padding, rows * step_y - padding
        if max(width, height) > MAX_DIMENSION or width * height > MAX_FRAME_PIXELS:
            raise ValueError(
                f"the sheet would be {width}x{height} pixels; the limit is {MAX_DIMENSION} per side"
                f" and {MAX_FRAME_PIXELS} in total (change columns, scale or the assets)"
            )
        sheet = Image.new("RGBA", (width, height), (0, 0, 0, 0))
        entries, tags = [], []
        for asset in assets:
            first = len(entries)
            for index, (frame, duration) in enumerate(read_frames(Path(asset.path), scale)):
                row, column = divmod(len(entries), columns)
                x, y = column * step_x, row * step_y
                sheet.paste(frame, (x, y))
                entries.append(frame_entry(asset, index, x, y, frame.size, duration))
            tags.append({"name": asset.name, "from": first, "to": len(entries) - 1,
                         "direction": "forward"})
        buffer = io.BytesIO()
        sheet.save(buffer, "PNG")
        data = buffer.getvalue()
        content = json.dumps([entries, tags]).encode("utf-8")
        digest = hashlib.sha256(hashlib.sha256(data).digest() + content).hexdigest()
        image_path = self.target(project_id, digest, "png")
        metadata = {
            "frames": entries,
            "meta": {
                "app": "SpriteForge MCP",
                "version": __version__,
                "image": image_path.name,
                "format": "RGBA8888",
                "size": {"w": width, "h": height},
                "scale": str(scale),
                "frameTags": tags,
            },
        }
        metadata_path = image_path.with_suffix(".json")
        atomic_write(image_path, data)
        atomic_write(
            metadata_path, json.dumps(metadata, ensure_ascii=False, indent=2).encode("utf-8")
        )
        return Export(
            path=str(image_path),
            metadata_path=str(metadata_path),
            width=width,
            height=height,
            frame_count=len(entries),
            byte_size=len(data),
        )

    def gif(self, project_id: str, asset_id: str, scale: int = 1) -> Export:
        check_range(scale, 1, MAX_SCALE, "scale")
        asset = self.assets.get(project_id, asset_id)
        width, height = asset.width * scale, asset.height * scale
        if max(width, height) > MAX_DIMENSION:
            raise ValueError(f"the GIF must be at most {MAX_DIMENSION} pixels per side")
        if width * height * asset.frame_count > MAX_FRAME_PIXELS:
            raise ValueError(f"the GIF must have at most {MAX_FRAME_PIXELS} pixels in all frames")
        frames = read_frames(Path(asset.path), scale)
        images = [gif_frame(frame) for frame, _ in frames]
        buffer = io.BytesIO()
        images[0].save(
            buffer,
            "GIF",
            save_all=True,
            append_images=images[1:],
            duration=[max(GIF_MIN_DURATION_MS, duration) for _, duration in frames],
            loop=0,
            disposal=2,
            transparency=CLEAR,
            optimize=False,
        )
        data = buffer.getvalue()
        path = self.target(project_id, hashlib.sha256(data).hexdigest(), "gif")
        atomic_write(path, data)
        return Export(
            path=str(path),
            width=width,
            height=height,
            frame_count=len(frames),
            byte_size=len(data),
        )


def frame_entry(
    asset: Asset, index: int, x: int, y: int, size: tuple[int, int], duration: int
) -> dict:
    """One frame in the JSON array layout Aseprite writes, which common game engines import."""
    width, height = size
    return {
        "filename": f"{asset.name} {index}",
        "frame": {"x": x, "y": y, "w": width, "h": height},
        "rotated": False,
        "trimmed": False,
        "spriteSourceSize": {"x": 0, "y": 0, "w": width, "h": height},
        "sourceSize": {"w": width, "h": height},
        "duration": duration,
    }
