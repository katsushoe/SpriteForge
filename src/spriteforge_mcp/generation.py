"""Sprite generation jobs and their providers.

`generate_sprite` validates a request, stores it as a `generate_sprite` job, and the daemon's job
worker renders it with the chosen provider and records the result as a project asset (a PNG, or an
animated PNG when more than one frame was asked for). The built-in `mock` provider draws a
deterministic, symmetric pixel-art figure from the seed and prompt without any network access, so
the whole pipeline can be exercised before a real image provider is connected. The billed
`pixellab` provider (see `pixellab.py`) is accepted only when its gate allows it.
"""

import colorsys
import hashlib
import io
import math
import random
import secrets
from typing import Literal, Protocol

from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from spriteforge_mcp import pixellab
from spriteforge_mcp.assets import AssetStore
from spriteforge_mcp.config import Paths, Settings
from spriteforge_mcp.jobs import Handler, JobContext, JobError
from spriteforge_mcp.projects import clean_text

KIND = "generate_sprite"
PROMPT_MAX = 1000
MAX_SEED = 2**31 - 1
ProviderName = Literal["mock", "pixellab"]


class GenerationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    prompt: str
    width: int = Field(default=32, ge=8, le=256)
    height: int = Field(default=32, ge=8, le=256)
    frames: int = Field(default=1, ge=1, le=16)
    frame_duration_ms: int = Field(default=100, ge=20, le=1000)
    seed: int = Field(ge=0, le=MAX_SEED)
    provider: ProviderName = "mock"
    name: str | None = None

    @field_validator("prompt")
    @classmethod
    def check_prompt(cls, value: str) -> str:
        return clean_text(value, PROMPT_MAX, "prompt", required=True)


class Progress(Protocol):
    def __call__(self, stage: str, completed: int = 0, total: int | None = None) -> None: ...


class Provider(Protocol):
    def generate(self, request: GenerationRequest, progress: Progress) -> list[Image.Image]:
        """Return `request.frames` RGBA frames of `request.width` x `request.height` pixels."""


class MockProvider:
    """Offline provider: the same seed and prompt always give the same pixels."""

    def generate(self, request: GenerationRequest, progress: Progress) -> list[Image.Image]:
        digest = hashlib.sha256(f"{request.seed}\n{request.prompt}".encode()).digest()
        rng = random.Random(int.from_bytes(digest[:8], "big"))
        bob = 1 if request.frames > 1 else 0
        mask = figure_mask(rng, request.width - 2, request.height - 2 - bob)
        hue, saturation = rng.random(), 0.5 + rng.random() * 0.3
        frames = []
        for index in range(request.frames):
            progress("rendering frames", index, request.frames)
            # Every frame differs (a small hue drift plus a bob), so encoders keep them all.
            shift = index * 24 / 360 / request.frames
            dy = round((1 - math.cos(2 * math.pi * index / request.frames)) / 2) * bob
            frames.append(render(mask, request.width, request.height, dy, hue + shift, saturation))
        return frames


def figure_mask(rng: random.Random, width: int, height: int) -> list[list[bool]]:
    """A left-right symmetric blob, denser near the centre, without isolated pixels."""
    half = (width + 1) // 2
    grid = [[False] * width for _ in range(height)]
    for y in range(height):
        for x in range(half):
            dx = (half - 1 - x) / half
            dy = abs(y + 0.5 - height / 2) / (height / 2)
            if rng.random() < 0.95 - 0.8 * (dx * dx + dy * dy):
                grid[y][x] = grid[y][width - 1 - x] = True

    def neighbours(x, y):
        return sum(
            grid[y + j][x + i]
            for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1))
            if 0 <= x + i < width and 0 <= y + j < height
        )

    for y in range(height):
        for x in range(width):
            if grid[y][x] and neighbours(x, y) == 0:
                grid[y][x] = False
    grid[height // 2][width // 2] = grid[height // 2][(width - 1) // 2] = True
    return grid


def shade(hue: float, saturation: float, value: float) -> tuple[int, int, int, int]:
    red, green, blue = colorsys.hsv_to_rgb(hue % 1.0, saturation, value)
    return round(red * 255), round(green * 255), round(blue * 255), 255


def render(mask, width, height, dy, hue, saturation) -> Image.Image:
    """Fill the mask with three vertical shades and draw a dark outline around it."""
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    pixels = image.load()
    rows = len(mask)
    tones = [shade(hue, saturation, value) for value in (0.95, 0.75, 0.55)]
    for y, row in enumerate(mask):
        for x, filled in enumerate(row):
            if filled:
                pixels[x + 1, y + 1 + dy] = tones[min(2, y * 3 // rows)]
    outline = shade(hue, saturation * 0.8, 0.2)
    body = {(x, y) for x in range(width) for y in range(height) if pixels[x, y][3]}
    for x, y in body:
        for i, j in ((1, 0), (-1, 0), (0, 1), (0, -1)):
            if (x + i, y + j) not in body and 0 <= x + i < width and 0 <= y + j < height:
                pixels[x + i, y + j] = outline
    return image


def encode(frames: list[Image.Image], duration: int) -> bytes:
    buffer = io.BytesIO()
    extra = {}
    if len(frames) > 1:
        extra = {"save_all": True, "append_images": frames[1:], "duration": duration, "loop": 0,
                 "disposal": 1, "blend": 0}
    frames[0].save(buffer, "PNG", optimize=True, **extra)
    return buffer.getvalue()


def build_providers(paths: Paths | None = None) -> dict[str, Provider]:
    """The mock provider always; PixelLab when a data root is known (it checks its own gate)."""
    providers: dict[str, Provider] = {"mock": MockProvider()}
    if paths is not None:
        providers[pixellab.NAME] = pixellab.PixelLabProvider(paths, paths.settings)
    return providers


def available_providers(paths: Paths, settings: Settings) -> list[str]:
    names = ["mock"]
    if pixellab.unavailable_reason(paths, settings) is None:
        names.append(pixellab.NAME)
    return names


def request_params(prompt: str, width: int, height: int, frames: int, frame_duration_ms: int,
                   seed: int | None, provider: str, name: str | None,
                   paths: Paths | None = None) -> dict:
    """Validate a tool request; a missing seed is chosen now so a retry renders the same image.

    Billed providers are refused here, before a job exists, when they cannot run.
    """
    request = GenerationRequest(
        prompt=prompt, width=width, height=height, frames=frames,
        frame_duration_ms=frame_duration_ms,
        seed=secrets.randbelow(MAX_SEED + 1) if seed is None else seed,
        provider=provider, name=name,
    )
    if request.provider == pixellab.NAME:
        if paths is None:
            raise ValueError("the pixellab provider needs the daemon's data root")
        reason = pixellab.unavailable_reason(paths, paths.settings())
        if reason:
            raise ValueError(reason)
        pixellab.check_request(request.width, request.height, request.frames)
    return request.model_dump()


def generation_handler(assets: AssetStore, providers: dict[str, Provider]) -> Handler:
    def run(context: JobContext) -> dict:
        try:
            request = GenerationRequest.model_validate(context.job.params)
        except ValidationError as error:
            raise JobError("the stored generation request is invalid") from error
        provider = providers.get(request.provider)
        if provider is None:
            raise JobError(f"the {request.provider} provider is not available in this process")
        frames = provider.generate(request, context.progress)
        context.progress("saving asset", request.frames, request.frames)
        data = encode(frames, request.frame_duration_ms)
        asset = assets.add(
            context.job.project_id, data, request.name, f"{request.provider}-{request.seed}.png"
        )
        if asset.frame_count != request.frames:
            raise JobError(f"the provider returned {asset.frame_count} distinct frame(s)")
        return {
            "asset_id": asset.id,
            "provider": request.provider,
            "seed": request.seed,
            "width": asset.width,
            "height": asset.height,
            "frames": asset.frame_count,
        }

    return run


def handlers(assets: AssetStore, paths: Paths | None = None) -> dict[str, Handler]:
    return {KIND: generation_handler(assets, build_providers(paths))}
