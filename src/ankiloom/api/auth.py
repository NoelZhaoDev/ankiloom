from __future__ import annotations

import hashlib
import hmac
import re
import time
from typing import Any
from urllib.parse import unquote

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from ankiloom.models import ErrorCode

SESSION_COOKIE_NAME = "ankiloom_session"
MEDIA_TICKET_QUERY_PARAM = "mt"

_SIGNED_DICT_ASSET_PATH_RE = re.compile(r"^/api/dicts/([^/]+)/s/([^/]+)/assets/.+")
_EXPORT_DOWNLOAD_PATH_RE = re.compile(r"^/api/anki/exports/[^/]+/download$")

_PUBLIC_API_EXACT_PATHS = frozenset(
    {
        "/api/health",
        "/api/auth/status",
        "/api/auth/login",
        "/api/auth/logout",
    }
)


def _sign_session(token: str, expires_ts: int) -> str:
    msg = f"ankiloom-session:{expires_ts}".encode()
    return hmac.new(token.encode("utf-8"), msg, hashlib.sha256).hexdigest()


def _sign_ticket(token: str, scope: str, expires_ts: int) -> str:
    msg = f"ankiloom-ticket:{scope}:{expires_ts}".encode()
    return hmac.new(token.encode("utf-8"), msg, hashlib.sha256).hexdigest()[:32]


def build_scoped_ticket(token: str, scope: str, *, ttl_sec: int = 86400) -> str:
    """Create a short-lived HMAC ticket scoped to a read-only resource (never exposes raw api_token)."""
    cleaned = token.strip()
    if not cleaned:
        return ""
    expires_ts = int(time.time()) + max(60, int(ttl_sec))
    sig = _sign_ticket(cleaned, scope, expires_ts)
    return f"{expires_ts}.{sig}"


def verify_scoped_ticket(ticket: str | None, token: str, scope: str) -> bool:
    if not ticket or not token:
        return False
    parts = ticket.strip().split(".", 1)
    if len(parts) != 2:
        return False
    raw_exp, raw_sig = parts
    try:
        expires_ts = int(raw_exp)
    except ValueError:
        return False
    if expires_ts <= int(time.time()):
        return False
    expected = _sign_ticket(token.strip(), scope, expires_ts)
    return hmac.compare_digest(raw_sig, expected)


def build_session_cookie_value(token: str, *, max_age_sec: int) -> str:
    expires_ts = int(time.time()) + max(60, int(max_age_sec))
    sig = _sign_session(token, expires_ts)
    return f"{expires_ts}.{sig}"


def verify_session_cookie_value(cookie_value: str | None, token: str) -> bool:
    if not cookie_value or not token:
        return False
    parts = cookie_value.strip().split(".", 1)
    if len(parts) != 2:
        return False
    raw_exp, raw_sig = parts
    try:
        expires_ts = int(raw_exp)
    except ValueError:
        return False
    if expires_ts <= int(time.time()):
        return False
    expected = _sign_session(token, expires_ts)
    return hmac.compare_digest(raw_sig, expected)


def extract_bearer_or_api_key(request: Request) -> str | None:
    auth_header = request.headers.get("authorization", "").strip()
    if auth_header:
        lower = auth_header.lower()
        if lower.startswith("bearer "):
            val = auth_header[7:].strip()
            if val:
                return val
    api_key = request.headers.get("x-api-key", "").strip()
    if api_key:
        return api_key
    return None


def verify_api_token(candidate: str | None, expected_token: str) -> bool:
    if not candidate or not expected_token:
        return False
    return hmac.compare_digest(candidate.strip(), expected_token.strip())


def is_request_authenticated(request: Request, expected_token: str) -> bool:
    cleaned = expected_token.strip()
    if not cleaned:
        return True
    header_token = extract_bearer_or_api_key(request)
    if header_token and verify_api_token(header_token, cleaned):
        return True
    cookie_val = request.cookies.get(SESSION_COOKIE_NAME)
    return verify_session_cookie_value(cookie_val, cleaned)


def is_https_request(request: Request) -> bool:
    forwarded_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    if forwarded_proto:
        return forwarded_proto == "https"
    return request.url.scheme == "https"


class ApiTokenAuthMiddleware(BaseHTTPMiddleware):
    """Zero-dependency optional single-user auth gate.

    Disabled completely (zero overhead, zero login screen) when `config.auth.api_token` is empty.
    Protects all `/api/*` endpoints except `/api/health` and `/api/auth/*`, accepting either
    `Authorization: Bearer <token>`, `X-API-Key: <token>`, or signed `HttpOnly` session cookie.
    """

    async def dispatch(self, request: Request, call_next: Any):
        path = request.url.path
        if not path.startswith("/api/"):
            return await call_next(request)
        if path in _PUBLIC_API_EXACT_PATHS:
            return await call_next(request)

        container = getattr(request.app.state, "container", None)
        expected_token = (
            container.config.auth.api_token.strip()
            if container is not None and getattr(container.config, "auth", None) is not None
            else ""
        )
        if not expected_token:
            return await call_next(request)

        if is_request_authenticated(request, expected_token):
            return await call_next(request)

        # Allow scoped HMAC tickets for read-only media/export/sandboxed-iframe asset requests
        # (fixes opaque-origin iframe CSS/JS 401s and iOS AppleCoreMedia <audio> cookie drops)
        if request.method in ("GET", "HEAD"):
            asset_match = _SIGNED_DICT_ASSET_PATH_RE.match(path)
            if asset_match:
                dict_id = unquote(asset_match.group(1))
                ticket = unquote(asset_match.group(2))
                if verify_scoped_ticket(ticket, expected_token, f"dict:{dict_id}"):
                    return await call_next(request)

            if path == "/api/media/stream" or _EXPORT_DOWNLOAD_PATH_RE.match(path):
                mt = request.query_params.get(MEDIA_TICKET_QUERY_PARAM)
                if verify_scoped_ticket(mt, expected_token, "media"):
                    return await call_next(request)

        return JSONResponse(
            status_code=401,
            content={
                "detail": {
                    "error_code": ErrorCode.E_AUTH_REQ,
                    "message": "需要访问口令，请先登录或在请求头携带 Authorization: Bearer <token>",
                }
            },
        )
