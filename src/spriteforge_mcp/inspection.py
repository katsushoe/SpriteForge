"""Deterministic per-frame checks of an animated sprite (`inspect_frames`).

Frames are decoded one at a time, so memory stays at one frame. The metrics describe pixels only:
they can show that frames moved, changed colors or repeat, never that they show the same character.
"""

import hashlib
from pathlib import Path
from statistics import median

from PIL import Image
from pydantic import BaseModel

from spriteforge_mcp.assets import MAX_COLORS, AssetStore

MAX_TOLERANCE = 64
MAX_LISTED = 32  # frame indexes listed per issue


class FrameReport(BaseModel):
    index: int
    duration_ms: int | None
    empty: bool
    duplicate_of: int | None
    opaque_bbox: list[int] | None
    opaque_pixels: int
    semi_transparent_pixels: int
    color_count: int | None
    new_colors: int | None
    anchor_dx: float | None
    baseline_dy: int | None


class Issue(BaseModel):
    code: str
    frames: list[int]
    detail: str


class FrameInspection(BaseModel):
    asset_id: str
    width: int
    height: int
    frame_count: int
    tolerance_px: int
    issues: list[Issue]
    frames: list[FrameReport]


def measure(frame: Image.Image) -> dict:
    alpha = frame.getchannel("A")
    histogram = alpha.histogram()
    total = frame.width * frame.height
    # Pixels hidden by alpha 0 may keep any RGB value; clear them so they do not count.
    visible = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    visible.paste(frame, mask=alpha.point(lambda value: 255 if value else 0))
    colors = visible.getcolors(maxcolors=MAX_COLORS + 1)
    palette = None if colors is None else {c for _, c in colors if c[3] > 0}
    return {
        "bbox": alpha.getbbox(),
        "opaque": total - histogram[0],
        "semi": total - histogram[0] - histogram[255],
        "palette": palette if palette is None or len(palette) <= MAX_COLORS else None,
        "digest": hashlib.sha256(visible.tobytes()).hexdigest(),
    }


def inspect_image(path: Path, asset_id: str, tolerance: int) -> FrameInspection:
    measured = []
    with Image.open(path) as image:
        width, height = image.size
        for index in range(getattr(image, "n_frames", 1)):
            image.seek(index)
            duration = image.info.get("duration")
            values = measure(image.convert("RGBA"))
            values["duration"] = round(duration) if duration else None
            measured.append(values)
    filled = [m for m in measured if m["bbox"]]
    # Drift is measured from the median, so one odd frame does not shift every other frame.
    anchor_x = median((m["bbox"][0] + m["bbox"][2]) / 2 for m in filled) if filled else 0
    baseline = median(m["bbox"][3] for m in filled) if filled else 0
    reference = next((m["palette"] for m in filled), None)
    first_seen: dict[str, int] = {}
    frames = []
    for index, m in enumerate(measured):
        bbox, palette = m["bbox"], m["palette"]
        new_colors = None
        if palette is not None and reference is not None:
            new_colors = len(palette - reference)
        duplicate_of = first_seen.get(m["digest"])
        if duplicate_of is None:
            first_seen[m["digest"]] = index
        frames.append(
            FrameReport(
                index=index,
                duration_ms=m["duration"],
                empty=bbox is None,
                duplicate_of=duplicate_of,
                opaque_bbox=list(bbox) if bbox else None,
                opaque_pixels=m["opaque"],
                semi_transparent_pixels=m["semi"],
                color_count=None if palette is None else len(palette),
                new_colors=new_colors,
                anchor_dx=round((bbox[0] + bbox[2]) / 2 - anchor_x, 1) if bbox else None,
                baseline_dy=round(bbox[3] - baseline) if bbox else None,
            )
        )
    return FrameInspection(
        asset_id=asset_id,
        width=width,
        height=height,
        frame_count=len(frames),
        tolerance_px=tolerance,
        issues=find_issues(frames, tolerance),
        frames=frames,
    )


def find_issues(frames: list[FrameReport], tolerance: int) -> list[Issue]:
    checks = [
        ("empty_frame", lambda f: f.empty, "frames with no visible pixel"),
        ("duplicate_frame", lambda f: f.duplicate_of is not None,
         "frames identical to an earlier frame (see duplicate_of)"),
        ("anchor_drift", lambda f: f.anchor_dx is not None and abs(f.anchor_dx) > tolerance,
         f"horizontal center of the visible pixels moves more than {tolerance} px"),
        ("baseline_drift", lambda f: f.baseline_dy is not None and abs(f.baseline_dy) > tolerance,
         f"bottom edge of the visible pixels moves more than {tolerance} px"),
        ("palette_drift", lambda f: bool(f.new_colors),
         "colors that the first non-empty frame does not use"),
        ("semi_transparency", lambda f: f.semi_transparent_pixels > 0,
         "partially transparent pixels (unusual in pixel art; GIF export drops them)"),
    ]
    issues = []
    for code, matches, detail in checks:
        found = [f.index for f in frames if matches(f)]
        if found:
            hidden = len(found) - MAX_LISTED
            more = f" ({hidden} more not listed)" if hidden > 0 else ""
            issues.append(Issue(code=code, frames=found[:MAX_LISTED], detail=detail + more))
    return issues


class Inspector:
    def __init__(self, assets: AssetStore):
        self.assets = assets

    def inspect(self, project_id: str, asset_id: str, tolerance_px: int = 1) -> FrameInspection:
        if not 0 <= tolerance_px <= MAX_TOLERANCE:
            raise ValueError(f"tolerance_px must be 0..{MAX_TOLERANCE}")
        asset = self.assets.get(project_id, asset_id)
        return inspect_image(Path(asset.path), asset.id, tolerance_px)
