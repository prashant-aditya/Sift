"""Verification of Supabase access tokens.

Supabase projects sign access tokens one of two ways:

* **Asymmetric** (ES256/RS256, the default for new projects): verified with
  the project's public keys from ``<SUPABASE_URL>/auth/v1/.well-known/jwks.json``.
* **Shared secret** (HS256, "legacy JWT secret"): verified with
  ``SUPABASE_JWT_SECRET``. Also used by the integration tests.

The token header says which one a token uses.
"""

from __future__ import annotations

import asyncio
from typing import Any

import jwt
from fastapi import HTTPException, status
from jwt import ExpiredSignatureError, InvalidTokenError, PyJWKClient
from jwt.exceptions import PyJWKClientError

from app.config import get_settings
from app.observability import traced

_ASYMMETRIC_ALGORITHMS = ("ES256", "RS256")
_AUDIENCE = "authenticated"
_JWKS_CACHE_SECONDS = 3600
# The audience is checked below. Supabase tokens always expire; one that never
# does wasn't made by Supabase.
_DECODE_OPTIONS: Any = {"verify_aud": False, "require": ["exp"]}

_jwks_clients: dict[str, PyJWKClient] = {}


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _unavailable(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=detail)


def _jwks_client(supabase_url: str) -> PyJWKClient:
    url = f"{supabase_url}/auth/v1/.well-known/jwks.json"
    client = _jwks_clients.get(url)
    if client is None:
        client = PyJWKClient(url, cache_keys=True, lifespan=_JWKS_CACHE_SECONDS)
        _jwks_clients[url] = client
    return client


def _check_audience(payload: dict[str, Any]) -> None:
    # Supabase user tokens carry aud="authenticated"; tokens without an aud
    # claim (the integration tests) are accepted.
    aud = payload.get("aud")
    if aud is None:
        return
    audiences = aud if isinstance(aud, list) else [aud]
    if _AUDIENCE not in audiences:
        raise _unauthorized("Invalid token")


@traced("auth.verify_token", inputs=(), output=False)
async def decode_supabase_token(token: str) -> dict[str, Any]:
    """Return the verified claims of a Supabase access token.

    Raises 401 for an invalid or expired token and 503 when verification isn't
    configured for the token's signing method.
    """
    settings = get_settings()
    try:
        alg = jwt.get_unverified_header(token).get("alg")
    except InvalidTokenError as exc:
        raise _unauthorized("Invalid token") from exc

    try:
        if alg == "HS256":
            secret = (settings.supabase_jwt_secret or "").strip()
            if not secret:
                raise _unavailable("Supabase auth not configured")
            payload = jwt.decode(
                token,
                secret,
                algorithms=["HS256"],
                options=_DECODE_OPTIONS,
            )
        elif alg in _ASYMMETRIC_ALGORITHMS:
            base = (settings.supabase_url or "").strip().rstrip("/")
            if not base:
                raise _unavailable("Supabase auth not configured (set SUPABASE_URL)")
            try:
                # PyJWKClient does blocking I/O the first time (then caches).
                key = await asyncio.to_thread(
                    _jwks_client(base).get_signing_key_from_jwt, token
                )
            except PyJWKClientError as exc:
                if "Unable to find a signing key" in str(exc):
                    raise _unauthorized("Invalid token") from exc
                raise _unavailable("Could not fetch Supabase signing keys") from exc
            payload = jwt.decode(
                token,
                key.key,
                algorithms=[alg],
                issuer=f"{base}/auth/v1",
                options=_DECODE_OPTIONS,
            )
        else:
            raise _unauthorized("Invalid token")
    except ExpiredSignatureError as exc:
        raise _unauthorized("Token expired") from exc
    except InvalidTokenError as exc:
        raise _unauthorized("Invalid token") from exc

    _check_audience(payload)
    return payload
