"""Sign-in of app installations: a random token given once at
registration, of which the server keeps only the SHA-256."""

import hashlib
from typing import Annotated

from fastapi import Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.base import get_session
from app.db.models.user import User


def token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def current_user(
    session: Annotated[AsyncSession, Depends(get_session)], authorization: Annotated[str, Header()] = "",
) -> User:
    scheme, _, token = authorization.partition(" ")
    user = None
    if scheme.lower() == "bearer" and token:
        user = (await session.execute(select(User).where(User.api_token_hash == token_hash(token)))).scalar_one_or_none()
    if user is None:
        raise HTTPException(401, "a valid token is required", headers={"WWW-Authenticate": "Bearer"})
    if user.is_banned:
        raise HTTPException(403, "this account is blocked")
    return user
