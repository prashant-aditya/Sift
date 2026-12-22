from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timezone
from typing import Optional

from fastapi import Header, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.api.tokens import decode_supabase_token
from app.db.models import User
from app.observability import annotate_trace


def _require_sessionmaker(request: Request) -> async_sessionmaker[AsyncSession]:
    sm = getattr(request.app.state, "db_sessionmaker", None)
    if sm is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Database not configured",
        )
    return sm


async def get_db(request: Request) -> AsyncIterator[AsyncSession]:
    sm = _require_sessionmaker(request)
    async with sm() as session:
        yield session


def _unauthorized(detail: str = "Not authenticated") -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise _unauthorized("Invalid Authorization header")
    return parts[1].strip()


def _email_claim(payload: dict) -> Optional[str]:
    email = payload.get("email")
    if not isinstance(email, str):
        return None
    email = email.strip()
    return email[:320] if email else None


async def _get_or_create_user(
    *, db: AsyncSession, external_id: str, email: Optional[str] = None
) -> User:
    ext = (external_id or "").strip()
    if not ext:
        raise _unauthorized("Token missing 'sub' claim")

    existing = (
        await db.execute(select(User).where(User.external_id == ext))
    ).scalar_one_or_none()
    if existing is not None:
        # Keep the email current (shown to collaborators on shared sessions).
        if email and existing.email != email:
            existing.email = email
            existing.updated_at = datetime.now(timezone.utc)
            await db.commit()
        return existing

    now = datetime.now(timezone.utc)
    user = User(
        id=uuid.uuid4(), external_id=ext, email=email, created_at=now, updated_at=now
    )
    db.add(user)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        # Handle possible race: another request created the user concurrently.
        existing = (
            await db.execute(select(User).where(User.external_id == ext))
        ).scalar_one_or_none()
        if existing is not None:
            return existing
        raise
    await db.refresh(user)
    return user


async def _user_for_token(request: Request, token: str) -> User:
    """The signed-in user, from a short database session of its own.

    The connection goes back to the pool before the route runs. Holding it for
    the whole request made every request need two at once, so a burst of
    signed-in requests used up the pool and then waited for each other.
    """
    sm = _require_sessionmaker(request)
    payload = await decode_supabase_token(token)
    sub = payload.get("sub")
    async with sm() as db:
        user = await _get_or_create_user(
            db=db,
            external_id=str(sub) if sub is not None else "",
            email=_email_claim(payload),
        )
    annotate_trace(user_id=str(user.id))
    return user


async def get_current_user(
    request: Request,
    authorization: Optional[str] = Header(None, alias="Authorization"),
) -> User:
    token = _extract_bearer_token(authorization)
    if token is None:
        raise _unauthorized()
    return await _user_for_token(request, token)


async def get_optional_user(
    request: Request,
    authorization: Optional[str] = Header(None, alias="Authorization"),
) -> Optional[User]:
    token = _extract_bearer_token(authorization)
    if token is None:
        return None
    # Only require DB when a token is actually provided.
    return await _user_for_token(request, token)
