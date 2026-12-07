import base64
import hashlib
import re
import secrets
from unittest.mock import Mock
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from spriteforge_mcp.config import Paths, Settings
from spriteforge_mcp.oauth import CONSENT_PATH, MAX_CLIENTS, LoopbackOAuthProvider
from spriteforge_mcp.server import build_http_app

ORIGIN = "http://127.0.0.1:8765"
REDIRECT = "http://localhost:43210/callback"
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}
INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "1"},
    },
}


@pytest.fixture
def anyio_backend():
    return "asyncio"


@pytest.fixture
def paths(tmp_path):
    result = Paths(tmp_path)
    result.initialize()
    return result


@pytest.fixture
async def client(paths):
    app = build_http_app(paths, Settings(mcp_auth="oauth"), "local-token", Mock())
    async with app.app.router.lifespan_context(app.app):
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=ORIGIN
        ) as connection:
            yield connection


async def register(connection, redirect=REDIRECT):
    body = {
        "redirect_uris": [redirect],
        "token_endpoint_auth_method": "none",
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "client_name": "Test <Client>",
    }
    return await connection.post("/register", json=body)


async def authorize(connection, client_id):
    verifier = secrets.token_urlsafe(48)
    challenge = (
        base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    )
    query = {
        "response_type": "code",
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "state": "state-1",
        "scope": "spriteforge",
        "resource": f"{ORIGIN}/mcp",
    }
    response = await connection.get("/authorize", params=query)
    assert response.status_code == 302
    consent = urlparse(response.headers["location"])
    assert consent.path == CONSENT_PATH
    return consent, verifier


async def consent_decision(connection, consent, decision):
    page = await connection.get(f"{CONSENT_PATH}?{consent.query}")
    assert page.status_code == 200
    assert page.headers["x-frame-options"] == "DENY"
    assert "Test &lt;Client&gt;" in page.text
    csrf = re.search(r"name='csrf' value='([^']+)'", page.text).group(1)
    request_id = parse_qs(consent.query)["request"][0]
    return await connection.post(
        CONSENT_PATH,
        data={"request": request_id, "csrf": csrf, "decision": decision},
        headers={"Origin": ORIGIN},
    )


async def full_grant(connection):
    client_id = (await register(connection)).json()["client_id"]
    consent, verifier = await authorize(connection, client_id)
    response = await consent_decision(connection, consent, "allow")
    assert response.status_code == 303
    redirect = parse_qs(urlparse(response.headers["location"]).query)
    assert redirect["state"] == ["state-1"]
    form = {
        "grant_type": "authorization_code",
        "code": redirect["code"][0],
        "redirect_uri": REDIRECT,
        "client_id": client_id,
        "code_verifier": verifier,
    }
    tokens = await connection.post("/token", data=form)
    assert tokens.status_code == 200
    return client_id, tokens.json(), form


async def initialize(connection, token):
    headers = {**MCP_HEADERS, "Authorization": f"Bearer {token}"}
    return await connection.post("/mcp", json=INITIALIZE, headers=headers)


@pytest.mark.anyio
async def test_unauthenticated_mcp_points_clients_to_oauth_discovery(client):
    response = await client.post("/mcp", json=INITIALIZE, headers=MCP_HEADERS)
    assert response.status_code == 401
    assert "/.well-known/oauth-protected-resource/mcp" in response.headers["www-authenticate"]
    resource = (await client.get("/.well-known/oauth-protected-resource/mcp")).json()
    assert resource["resource"] == f"{ORIGIN}/mcp"
    server = (await client.get("/.well-known/oauth-authorization-server")).json()
    assert server["registration_endpoint"] == f"{ORIGIN}/register"
    assert server["code_challenge_methods_supported"] == ["S256"]


@pytest.mark.anyio
async def test_local_token_still_authenticates_mcp(client):
    assert (await initialize(client, "local-token")).status_code == 200
    assert (await initialize(client, "wrong-token")).status_code == 401


@pytest.mark.anyio
async def test_consented_grant_reaches_mcp_but_not_daemon_control(client):
    _, tokens, _ = await full_grant(client)
    assert tokens["token_type"] == "Bearer" and tokens["refresh_token"]
    assert (await initialize(client, tokens["access_token"])).status_code == 200
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert (await client.get("/status", headers=headers)).status_code == 401


@pytest.mark.anyio
async def test_authorization_code_is_single_use(client):
    _, _, form = await full_grant(client)
    assert (await client.post("/token", data=form)).status_code == 400


@pytest.mark.anyio
async def test_denied_consent_redirects_with_access_denied(client):
    client_id = (await register(client)).json()["client_id"]
    consent, _ = await authorize(client, client_id)
    response = await consent_decision(client, consent, "deny")
    assert response.status_code == 303
    assert parse_qs(urlparse(response.headers["location"]).query)["error"] == ["access_denied"]


@pytest.mark.anyio
async def test_consent_rejects_wrong_csrf_and_foreign_origin(client):
    client_id = (await register(client)).json()["client_id"]
    consent, _ = await authorize(client, client_id)
    request_id = parse_qs(consent.query)["request"][0]
    form = {"request": request_id, "csrf": "wrong", "decision": "allow"}
    foreign = await client.post(CONSENT_PATH, data=form, headers={"Origin": "https://evil.test"})
    assert foreign.status_code == 403
    wrong = await client.post(CONSENT_PATH, data=form, headers={"Origin": ORIGIN})
    assert wrong.status_code == 400


@pytest.mark.anyio
async def test_consent_page_lets_browsers_send_its_origin(client):
    # With "no-referrer" browsers post the form with `Origin: null`, which the boundary rejects
    # (the 2026-12 sign-in failure). "same-origin" sends the real origin and still keeps the
    # referrer away from the client's redirect URI.
    client_id = (await register(client)).json()["client_id"]
    consent, _ = await authorize(client, client_id)
    page = await client.get(f"{CONSENT_PATH}?{consent.query}")
    assert page.status_code == 200
    assert page.headers["referrer-policy"] == "same-origin"
    request_id = parse_qs(consent.query)["request"][0]
    form = {"request": request_id, "csrf": "x", "decision": "allow"}
    null_origin = await client.post(CONSENT_PATH, data=form, headers={"Origin": "null"})
    assert null_origin.status_code == 403


@pytest.mark.anyio
@pytest.mark.parametrize(
    "redirect", ["https://evil.test/callback", "http://evil.test/callback", "ftp://localhost/x"]
)
async def test_registration_accepts_only_loopback_http_redirects(client, redirect):
    assert (await register(client, redirect)).status_code == 400


@pytest.mark.anyio
async def test_browser_cannot_register_clients(client):
    response = await client.post(
        "/register", json={"redirect_uris": [REDIRECT]}, headers={"Origin": "https://evil.test"}
    )
    assert response.status_code == 403


@pytest.mark.anyio
async def test_refresh_rotates_tokens(client):
    client_id, tokens, _ = await full_grant(client)
    form = {
        "grant_type": "refresh_token",
        "refresh_token": tokens["refresh_token"],
        "client_id": client_id,
    }
    rotated = await client.post("/token", data=form)
    assert rotated.status_code == 200
    assert (await initialize(client, tokens["access_token"])).status_code == 401
    assert (await initialize(client, rotated.json()["access_token"])).status_code == 200
    assert (await client.post("/token", data=form)).status_code == 400


@pytest.mark.anyio
async def test_revocation_stops_access_token(client):
    client_id, tokens, _ = await full_grant(client)
    # The SDK's revocation request model requires the client_secret field even for public clients.
    form = {"token": tokens["access_token"], "client_id": client_id, "client_secret": ""}
    assert (await client.post("/revoke", data=form)).status_code == 200
    assert (await initialize(client, tokens["access_token"])).status_code == 401


@pytest.mark.anyio
async def test_grants_survive_restart_and_are_stored_hashed_and_encrypted(paths):
    async def grant():
        app = build_http_app(paths, Settings(mcp_auth="oauth"), "local-token", Mock())
        async with app.app.router.lifespan_context(app.app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as connection:
                return (await full_grant(connection))[1]

    tokens = await grant()
    raw = paths.oauth_store.read_bytes()
    assert tokens["access_token"].encode() not in raw and b"access" not in raw
    app = build_http_app(paths, Settings(mcp_auth="oauth"), "local-token", Mock())
    async with app.app.router.lifespan_context(app.app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as connection:
            assert (await initialize(connection, tokens["access_token"])).status_code == 200


@pytest.mark.anyio
async def test_expired_access_token_is_rejected(paths):
    now = [1000.0]
    provider = LoopbackOAuthProvider(paths.oauth_store, "local-token", 8765, clock=lambda: now[0])
    tokens = provider.issue("client", ["spriteforge"])
    assert await provider.load_access_token(tokens.access_token) is not None
    now[0] += 3601
    assert await provider.load_access_token(tokens.access_token) is None


@pytest.mark.anyio
async def test_client_registry_is_bounded(client):
    first = (await register(client)).json()["client_id"]
    for _ in range(MAX_CLIENTS):
        assert (await register(client)).status_code == 201
    response = await client.get(
        "/authorize",
        params={"response_type": "code", "client_id": first, "code_challenge": "x" * 43},
    )
    assert response.status_code == 400


def test_unreadable_store_starts_empty(paths):
    paths.oauth_store.write_bytes(b"not dpapi")
    provider = LoopbackOAuthProvider(paths.oauth_store, "local-token", 8765)
    assert provider.clients == {} and provider.access == {}
