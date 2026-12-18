"""Who may read traces.

* Every viewer route answers **404** unless the viewer is on (dev only).
* **401** without a valid bearer token; **403** for a valid Supabase account
  that is not in ``TRACE_VIEWER_EMAILS`` (Sift's ``traces_viewer`` list).

Two kinds of token are accepted:

1. ``TRACE_VIEWER_KEY``: a shared dev key, compared in constant time.
2. A Supabase access token (the one Sift's frontend already sends), verified
   with ``SUPABASE_JWT_SECRET``. Its ``email`` claim must be on the list.
"""

from __future__ import annotations

import hmac
from dataclasses import dataclass
from typing import Optional

import jwt
from fastapi import Header, HTTPException, status
from jwt import ExpiredSignatureError, InvalidTokenError

from app.config import get_settings
from app.observability import trace_config


@dataclass(frozen=True)
class TraceViewer:
    email: str
    name: str
    user_id: str | None
    via: str


def require_viewer_enabled() -> None:
    if not trace_config.viewer_enabled():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not Found")


def _unauthorized(detail: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _bearer(authorization: Optional[str]) -> str | None:
    if not authorization:
        return None
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        return None
    return token.strip()


async def get_trace_viewer(
    authorization: Optional[str] = Header(None, alias="Authorization"),
) -> TraceViewer:
    token = _bearer(authorization)
    if token is None:
        raise _unauthorized("Not authenticated")

    key = trace_config.viewer_key()
    if key and hmac.compare_digest(token.encode(), key.encode()):
        return TraceViewer(
            email="viewer-key", name="Viewer key", user_id=None, via="key"
        )

    secret = (get_settings().supabase_jwt_secret or "").strip()
    if not secret:
        raise _unauthorized("Unknown viewer key")
    try:
        payload = jwt.decode(
            token, secret, algorithms=["HS256"], options={"verify_aud": False}
        )
    except ExpiredSignatureError as exc:
        raise _unauthorized("Token expired") from exc
    except InvalidTokenError as exc:
        raise _unauthorized("Invalid token") from exc

    email = str(payload.get("email") or "").strip().lower()
    if not email or email not in trace_config.viewer_emails():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This account is not a traces viewer",
        )
    meta = payload.get("user_metadata") or {}
    name = str(meta.get("full_name") or meta.get("name") or email)
    sub = payload.get("sub")
    return TraceViewer(
        email=email, name=name, user_id=str(sub) if sub else None, via="supabase"
    )
