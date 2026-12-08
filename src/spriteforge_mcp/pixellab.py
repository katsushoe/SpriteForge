"""PixelLab (https://www.pixellab.ai) image provider and its DPAPI-protected API token.

Only the synchronous `POST /v2/create-image-pixflux` endpoint is used: one transparent frame per
job. Requests are billed to the user's PixelLab account, so the provider is offered only while
`mcp_auth = "oauth"` limits tool calls to authenticated clients (or the user explicitly accepted
unauthenticated use with `allow_billed_without_auth = true`), and only once the user has stored
an API token with `spriteforge provider set-key pixellab`. The token never leaves this module except
in the Authorization header sent to api.pixellab.ai.
"""

import base64
import binascii
import io
from pathlib import Path

import httpx
from PIL import Image, UnidentifiedImageError

from spriteforge_mcp.config import Paths, Settings, atomic_write
from spriteforge_mcp.dpapi import protect
from spriteforge_mcp.jobs import JobError

NAME = "pixellab"
ENDPOINT = "https://api.pixellab.ai/v2/create-image-pixflux"
MIN_SIDE = 16
MIN_AREA = 32 * 32
MAX_TOKEN = 4096
MAX_RESPONSE = 8 * 1024 * 1024
DATA_URL_PREFIX = "data:image/png;base64,"
# Failure messages are stored with the job and shown to clients: they never echo the response.
ERRORS = {
    401: "PixelLab rejected the API token; store a new one with `spriteforge provider set-key "
         "pixellab`",
    402: "the PixelLab account has insufficient credits",
    422: "PixelLab rejected the request parameters",
    429: "PixelLab is rate limiting requests; retry the job later",
    529: "PixelLab is rate limiting requests; retry the job later",
}


def token_file(paths: Paths) -> Path:
    return paths.root / "secrets" / "pixellab-token.dpapi"


def store_token(paths: Paths, token: str) -> None:
    token = token.strip()
    if not token or len(token) > MAX_TOKEN or not token.isascii() or not token.isprintable():
        raise ValueError("the PixelLab API token must be 1 to 4096 printable ASCII characters")
    atomic_write(token_file(paths), protect(token.encode("ascii")))


def clear_token(paths: Paths) -> bool:
    path = token_file(paths)
    existed = path.exists()
    path.unlink(missing_ok=True)
    return existed


def load_token(paths: Paths) -> str | None:
    path = token_file(paths)
    if not path.exists():
        return None
    return protect(path.read_bytes(), decrypt=True).decode("ascii")


def unavailable_reason(paths: Paths, settings: Settings) -> str | None:
    """Why PixelLab cannot be used now, or None when it can."""
    if settings.mcp_auth != "oauth" and not settings.allow_billed_without_auth:
        return (
            'the pixellab provider is billed, so it requires mcp_auth = "oauth"'
            " (or allow_billed_without_auth = true) in settings.toml"
        )
    if not token_file(paths).exists():
        return "no PixelLab API token is stored; run `spriteforge provider set-key pixellab`"
    return None


def check_request(width: int, height: int, frames: int) -> None:
    if frames != 1:
        raise ValueError("the pixellab provider generates one frame per job (frames = 1)")
    if width < MIN_SIDE or height < MIN_SIDE or width * height < MIN_AREA:
        raise ValueError("the pixellab provider needs at least 16 pixels per side and 32x32 area")


class PixelLabProvider:
    def __init__(self, paths: Paths, settings_loader, transport: httpx.BaseTransport | None = None):
        self.paths = paths
        self.settings_loader = settings_loader
        self.transport = transport

    def generate(self, request, progress) -> list[Image.Image]:
        # Settings and token are re-read per job: either may have changed since it was queued.
        reason = unavailable_reason(self.paths, self.settings_loader())
        if reason:
            raise JobError(reason)
        try:
            check_request(request.width, request.height, request.frames)
        except ValueError as error:
            raise JobError(str(error)) from None
        try:
            token = load_token(self.paths)
        except (OSError, UnicodeDecodeError):
            raise JobError("the stored PixelLab API token cannot be read; store it again") from None
        progress("requesting image from PixelLab", 0, 1)
        body = {
            "description": request.prompt,
            "image_size": {"width": request.width, "height": request.height},
            "no_background": True,
            "seed": request.seed,
        }
        try:
            with httpx.Client(
                timeout=httpx.Timeout(180, connect=15),
                transport=self.transport,
                trust_env=False,
                follow_redirects=False,
            ) as client:
                response = client.post(
                    ENDPOINT, json=body, headers={"Authorization": f"Bearer {token}"}
                )
        except httpx.TimeoutException:
            raise JobError("PixelLab did not answer in time; retry the job later") from None
        except httpx.HTTPError:
            raise JobError("PixelLab could not be reached; check the network") from None
        if response.status_code != 200:
            message = ERRORS.get(response.status_code)
            raise JobError(message or f"PixelLab returned HTTP {response.status_code}")
        progress("decoding image", 1, 1)
        return [decode_image(response, request.width, request.height)]


def decode_image(response: httpx.Response, width: int, height: int) -> Image.Image:
    if len(response.content) > MAX_RESPONSE:
        raise JobError("PixelLab returned an unexpectedly large response")
    try:
        encoded = response.json()["image"]["base64"]
        if encoded.startswith(DATA_URL_PREFIX):
            encoded = encoded[len(DATA_URL_PREFIX):]
        data = base64.b64decode(encoded, validate=True)
        with Image.open(io.BytesIO(data)) as image:
            if image.format != "PNG" or image.size != (width, height):
                raise JobError("PixelLab returned an image of an unexpected format or size")
            return image.convert("RGBA")
    except JobError:
        raise
    except (ValueError, KeyError, TypeError, binascii.Error, UnidentifiedImageError, OSError):
        raise JobError("PixelLab returned a response that is not a PNG image") from None
