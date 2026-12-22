"""Auth endpoints: register, login, refresh, and the current user profile."""

from __future__ import annotations

from fastapi import APIRouter, Depends, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser
from app.core.ratelimit import rate_limit
from app.db.session import get_db
from app.models.user import User
from app.schemas.auth import (
    LogoutRequest,
    RefreshRequest,
    TokenPair,
    TokenResponse,
    UserCreate,
    UserLogin,
    UserRead,
)
from app.schemas.common import Message
from app.services.auth_service import AuthService

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post(
    "/register",
    response_model=TokenResponse,
    status_code=status.HTTP_201_CREATED,
    # Credential endpoints are throttled to blunt online guessing and signup
    # floods. Counted per IP here, since there is no user yet.
    dependencies=[rate_limit("auth")],
)
async def register(payload: UserCreate, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    """Create a new user account and immediately issue tokens."""
    service = AuthService(db)
    user = await service.register(payload)
    pair = await service.issue_tokens(user)
    await db.commit()
    return TokenResponse(
        access_token=pair.access_token,
        refresh_token=pair.refresh_token,
        expires_in=pair.expires_in,
        user=UserRead.model_validate(user),
    )


@router.post("/login", response_model=TokenResponse, dependencies=[rate_limit("auth")])
async def login(payload: UserLogin, db: AsyncSession = Depends(get_db)) -> TokenResponse:
    """Authenticate and return access + refresh tokens."""
    service = AuthService(db)
    response = await service.login(payload)
    await db.commit()
    return response


@router.post("/refresh", response_model=TokenPair, dependencies=[rate_limit("auth")])
async def refresh(payload: RefreshRequest, db: AsyncSession = Depends(get_db)) -> TokenPair:
    """Exchange a valid refresh token for a new token pair."""
    service = AuthService(db)
    pair = await service.refresh(payload)
    await db.commit()
    return pair


@router.get("/me", response_model=UserRead)
async def me(current_user: User = CurrentUser) -> User:
    """Return the authenticated user's profile."""
    return current_user


@router.post("/logout", response_model=Message)
async def logout(
    payload: LogoutRequest | None = None,
    current_user: User = CurrentUser,
    db: AsyncSession = Depends(get_db),
) -> Message:
    """Revoke the caller's refresh token (if supplied) so it cannot be reused.

    The access token that authenticated this call is left to expire on its
    own — see `app.core.token_revocation` for why only refresh tokens are
    denylisted.
    """
    service = AuthService(db)
    await service.logout(current_user, payload.refresh_token if payload else None)
    await db.commit()
    return Message(message="Logged out")
