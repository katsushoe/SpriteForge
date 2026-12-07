"""Loopback OAuth 2.1 authorization server so MCP clients can authenticate without helpers.

Claude Code runs a headersHelper at every connection with a fixed 10-second limit, which a busy
machine exceeds. With OAuth the client keeps and refreshes its own token over HTTP instead.
The local DPAPI token stays valid for the CLI, tray and environment-variable clients.
"""

import hashlib
import hmac
import html
import json
import logging
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from spriteforge_mcp.config import atomic_write
from spriteforge_mcp.dpapi import protect

SCOPE = "spriteforge"
LOCAL_CLIENT_ID = "spriteforge-local"
CONSENT_PATH = "/oauth/consent"
ACCESS_SECONDS = 3600
REFRESH_SECONDS = 30 * 86400
CODE_SECONDS = 300
CONSENT_SECONDS = 600
MAX_CLIENTS = 50
# Must match the consent page's CSP form-action, which also governs the post-consent redirect.
LOOPBACK_HOSTS = {"localhost", "127.0.0.1"}

logger = logging.getLogger(__name__)


def digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def auth_settings(port: int) -> AuthSettings:
    return AuthSettings(
        issuer_url=f"http://127.0.0.1:{port}/",
        resource_server_url=f"http://127.0.0.1:{port}/mcp",
        client_registration_options=ClientRegistrationOptions(
            enabled=True, valid_scopes=[SCOPE], default_scopes=[SCOPE]
        ),
        revocation_options=RevocationOptions(enabled=True),
        required_scopes=[SCOPE],
        validate_token_resource=True,
    )


@dataclass
class PendingConsent:
    client: OAuthClientInformationFull
    params: AuthorizationParams
    csrf: str
    expires_at: float


class LoopbackOAuthProvider:
    """Authorization server state: clients and hashed tokens persist under current-user DPAPI."""

    def __init__(self, store: Path, local_token: str, port: int, clock=time.time):
        self.store = store
        self.local_token = local_token
        self.origin = f"http://127.0.0.1:{port}"
        self.resource = f"{self.origin}/mcp"
        self.clock = clock
        self.pending: dict[str, PendingConsent] = {}
        self.codes: dict[str, AuthorizationCode] = {}
        self.clients: dict[str, dict] = {}
        self.access: dict[str, dict] = {}
        self.refresh: dict[str, dict] = {}
        self.load()

    def load(self) -> None:
        if not self.store.exists():
            return
        try:
            state = json.loads(protect(self.store.read_bytes(), decrypt=True))
            self.clients = state["clients"]
            self.access = state["access"]
            self.refresh = state["refresh"]
        except Exception as error:
            # Losing the grants only forces clients to authenticate again; the file is rewritten.
            logger.warning("OAuth store is unreadable and was reset: %s", type(error).__name__)

    def save(self) -> None:
        now = self.clock()
        self.access = {k: v for k, v in self.access.items() if v["expires_at"] > now}
        self.refresh = {k: v for k, v in self.refresh.items() if v["expires_at"] > now}
        state = {"clients": self.clients, "access": self.access, "refresh": self.refresh}
        atomic_write(self.store, protect(json.dumps(state).encode("utf-8")))

    def forget_client(self, client_id: str) -> None:
        self.clients.pop(client_id, None)
        self.access = {k: v for k, v in self.access.items() if v["client_id"] != client_id}
        self.refresh = {k: v for k, v in self.refresh.items() if v["client_id"] != client_id}

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        stored = self.clients.get(client_id)
        return OAuthClientInformationFull.model_validate(stored) if stored else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        for uri in client_info.redirect_uris or []:
            parsed = urlparse(str(uri))
            if parsed.scheme != "http" or parsed.hostname not in LOOPBACK_HOSTS:
                raise RegistrationError(
                    "invalid_redirect_uri", "Only loopback http redirect URIs are accepted"
                )
        while len(self.clients) >= MAX_CLIENTS:
            oldest = min(self.clients, key=lambda k: self.clients[k].get("client_id_issued_at", 0))
            self.forget_client(oldest)
        self.clients[client_info.client_id] = client_info.model_dump(mode="json", exclude_none=True)
        self.save()
        logger.info("OAuth client registered: %s", client_info.client_name or "unnamed")

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        if params.resource and params.resource.rstrip("/") != self.resource:
            raise AuthorizeError("invalid_request", "Unknown resource")
        now = self.clock()
        self.pending = {k: v for k, v in self.pending.items() if v.expires_at > now}
        request_id = secrets.token_urlsafe(32)
        self.pending[request_id] = PendingConsent(
            client, params, secrets.token_urlsafe(32), now + CONSENT_SECONDS
        )
        return f"{self.origin}{CONSENT_PATH}?request={request_id}"

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        code = self.codes.get(authorization_code)
        return code if code and code.client_id == client.client_id else None

    def issue(self, client_id: str, scopes: list[str]) -> OAuthToken:
        now = self.clock()
        access = secrets.token_urlsafe(32)
        refresh = secrets.token_urlsafe(32)
        self.refresh[digest(refresh)] = {
            "client_id": client_id,
            "scopes": scopes,
            "expires_at": int(now + REFRESH_SECONDS),
        }
        self.access[digest(access)] = {
            "client_id": client_id,
            "scopes": scopes,
            "expires_at": int(now + ACCESS_SECONDS),
            "refresh": digest(refresh),
        }
        self.save()
        return OAuthToken(
            access_token=access,
            token_type="Bearer",
            expires_in=ACCESS_SECONDS,
            scope=" ".join(scopes),
            refresh_token=refresh,
        )

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        if self.codes.pop(authorization_code.code, None) is None:
            raise TokenError("invalid_grant", "Authorization code was already used")
        return self.issue(client.client_id, authorization_code.scopes)

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        stored = self.refresh.get(digest(refresh_token))
        if not stored or stored["client_id"] != client.client_id:
            return None
        return RefreshToken(
            token=refresh_token,
            client_id=stored["client_id"],
            scopes=stored["scopes"],
            expires_at=stored["expires_at"],
            resource=self.resource,
        )

    def drop_refresh(self, key: str) -> None:
        self.refresh.pop(key, None)
        self.access = {k: v for k, v in self.access.items() if v["refresh"] != key}

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str]
    ) -> OAuthToken:
        # Rotation: the presented refresh token and its access tokens stop working.
        self.drop_refresh(digest(refresh_token.token))
        return self.issue(client.client_id, scopes)

    async def load_access_token(self, token: str) -> AccessToken | None:
        if hmac.compare_digest(token.encode("utf-8"), self.local_token.encode("ascii")):
            return AccessToken(
                token=token, client_id=LOCAL_CLIENT_ID, scopes=[SCOPE], resource=self.resource
            )
        stored = self.access.get(digest(token))
        if not stored or stored["expires_at"] <= self.clock():
            return None
        return AccessToken(
            token=token,
            client_id=stored["client_id"],
            scopes=stored["scopes"],
            expires_at=stored["expires_at"],
            resource=self.resource,
        )

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        key = digest(token.token)
        if key in self.access:
            key = self.access[key]["refresh"]
        self.drop_refresh(key)
        self.save()

    async def consent(self, request: Request) -> Response:
        """Browser page where the signed-in user approves or denies a client."""
        if request.method == "GET":
            request_id = request.query_params.get("request", "")
        else:
            form = await request.form()
            request_id = str(form.get("request", ""))
        pending = self.pending.get(request_id)
        if pending is None or pending.expires_at <= self.clock():
            return consent_page(EXPIRED_MESSAGE, 400)
        if request.method == "GET":
            return consent_form(request_id, pending)
        if not hmac.compare_digest(str(form.get("csrf", "")), pending.csrf):
            return consent_page(MISMATCH_MESSAGE, 400)
        del self.pending[request_id]
        redirect = str(pending.params.redirect_uri)
        state = pending.params.state
        name = pending.client.client_name or "unnamed"
        if form.get("decision") != "allow":
            logger.info("OAuth consent denied: %s", name)
            return RedirectResponse(
                construct_redirect_uri(redirect, error="access_denied", state=state), 303
            )
        code = secrets.token_urlsafe(32)
        self.codes = {k: v for k, v in self.codes.items() if v.expires_at > self.clock()}
        self.codes[code] = AuthorizationCode(
            code=code,
            scopes=pending.params.scopes or [SCOPE],
            expires_at=self.clock() + CODE_SECONDS,
            client_id=pending.client.client_id,
            code_challenge=pending.params.code_challenge,
            redirect_uri=pending.params.redirect_uri,
            redirect_uri_provided_explicitly=pending.params.redirect_uri_provided_explicitly,
            resource=self.resource,
        )
        logger.info("OAuth consent granted: %s", name)
        return RedirectResponse(construct_redirect_uri(redirect, code=code, state=state), 303)


EXPIRED_MESSAGE = "<p>この認可要求は無効か期限切れです。AIクライアントからやり直してください。</p>"
MISMATCH_MESSAGE = "<p>確認用の値が一致しません。AIクライアントからやり直してください。</p>"
PAGE_HEADERS = {
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
    "form-action 'self' http://localhost:* http://127.0.0.1:*; frame-ancestors 'none'",
    # Not "no-referrer": browsers then send `Origin: null` with the consent form's POST, and the
    # HTTP boundary (which only accepts this daemon's own origin) rejects it with 403.
    # "same-origin" keeps the referrer away from the client's redirect URI.
    "Referrer-Policy": "same-origin",
}
STYLE = (
    "body{font-family:'Segoe UI','Yu Gothic UI',sans-serif;max-width:36rem;margin:3rem auto;"
    "padding:0 1rem;color:#17212b}button{font-size:1rem;padding:.5rem 1.5rem;margin-right:.5rem}"
    "code{background:#eef2f5;padding:.1rem .3rem}"
)


def consent_page(body: str, status: int = 200) -> HTMLResponse:
    document = (
        f"<!doctype html><html lang='ja'><head><meta charset='utf-8'>"
        f"<title>SpriteForge MCP</title><style>{STYLE}</style></head>"
        f"<body><h1>SpriteForge MCP</h1>{body}</body></html>"
    )
    return HTMLResponse(document, status, headers=PAGE_HEADERS)


def consent_form(request_id: str, pending: PendingConsent) -> HTMLResponse:
    name = html.escape(pending.client.client_name or "名前のないクライアント")
    redirect = html.escape(str(pending.params.redirect_uri))
    body = (
        f"<p><strong>{name}</strong> が、このPCのSpriteForge MCPへの接続を求めています。</p>"
        f"<p>許可すると、このクライアントはSpriteForgeのツールを使えるようになります。"
        f"戻り先: <code>{redirect}</code></p>"
        f"<p>自分で接続を始めた覚えがない場合は「拒否」を選んでください。</p>"
        f"<form method='post' action='{CONSENT_PATH}'>"
        f"<input type='hidden' name='request' value='{html.escape(request_id)}'>"
        f"<input type='hidden' name='csrf' value='{html.escape(pending.csrf)}'>"
        f"<button type='submit' name='decision' value='allow'>許可</button>"
        f"<button type='submit' name='decision' value='deny'>拒否</button></form>"
    )
    return consent_page(body)
