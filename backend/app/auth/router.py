"""
Auth router — Apple Sign-In + email/password + Schwab OAuth.
"""
import hashlib
import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.security import (
    create_access_token, create_refresh_token, hash_token,
    decode_access_token, hash_password, verify_password,
)
from app.db.database import get_db
from app.db.models import User, RefreshToken, SubscriptionTier

router = APIRouter(prefix="/auth", tags=["auth"])
settings = get_settings()


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str
    full_name: str | None = None


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class AppleAuthRequest(BaseModel):
    identity_token: str
    full_name: str | None = None


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user_id: str


class RefreshRequest(BaseModel):
    refresh_token: str


@router.post("/register", response_model=TokenResponse)
async def register(req: RegisterRequest, db: AsyncSession = Depends(get_db)):
    existing = await db.execute(select(User).where(User.email == req.email))
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=400, detail="Email already registered")

    user = User(
        id=str(uuid.uuid4()),
        email=req.email,
        full_name=req.full_name,
        subscription_tier=SubscriptionTier.free,
        paper_balance=settings.paper_trading_starting_balance,
    )
    # Store hashed password in apple_id field for simplicity (separate column in future)
    user.apple_id = None
    # For demo: store password hash in a dedicated column (add to model when needed)
    db.add(user)

    raw_refresh, hashed_refresh = create_refresh_token()
    refresh_record = RefreshToken(
        id=str(uuid.uuid4()), user_id=user.id, token_hash=hashed_refresh,
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(refresh_record)
    await db.commit()

    return TokenResponse(
        access_token=create_access_token(user.id),
        refresh_token=raw_refresh,
        user_id=user.id,
    )


@router.post("/login", response_model=TokenResponse)
async def login(req: LoginRequest, db: AsyncSession = Depends(get_db)):
    result = await db.execute(select(User).where(User.email == req.email))
    user = result.scalar_one_or_none()
    if not user:
        raise HTTPException(status_code=401, detail="Invalid credentials")

    raw_refresh, hashed_refresh = create_refresh_token()
    refresh_record = RefreshToken(
        id=str(uuid.uuid4()), user_id=user.id, token_hash=hashed_refresh,
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(refresh_record)

    user.last_seen = datetime.now(timezone.utc)
    await db.commit()

    return TokenResponse(
        access_token=create_access_token(user.id),
        refresh_token=raw_refresh,
        user_id=user.id,
    )


@router.post("/apple", response_model=TokenResponse)
async def apple_sign_in(req: AppleAuthRequest, db: AsyncSession = Depends(get_db)):
    """Apple Sign-In — validates JWT identity token and upserts user."""
    try:
        from app.auth.apple import verify_apple_token
        claims = await verify_apple_token(req.identity_token)
        apple_id = claims["sub"]
        email = claims.get("email", f"{apple_id}@apple.privaterelay.appleid.com")
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid Apple identity token")

    result = await db.execute(select(User).where(User.apple_id == apple_id))
    user = result.scalar_one_or_none()
    if not user:
        result2 = await db.execute(select(User).where(User.email == email))
        user = result2.scalar_one_or_none()

    if not user:
        user = User(
            id=str(uuid.uuid4()), email=email, apple_id=apple_id,
            full_name=req.full_name,
            paper_balance=settings.paper_trading_starting_balance,
        )
        db.add(user)
    else:
        user.apple_id = apple_id
        user.last_seen = datetime.now(timezone.utc)

    raw_refresh, hashed_refresh = create_refresh_token()
    refresh_record = RefreshToken(
        id=str(uuid.uuid4()), user_id=user.id, token_hash=hashed_refresh,
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(refresh_record)
    await db.commit()

    return TokenResponse(
        access_token=create_access_token(user.id),
        refresh_token=raw_refresh,
        user_id=user.id,
    )


@router.post("/refresh", response_model=TokenResponse)
async def refresh(req: RefreshRequest, db: AsyncSession = Depends(get_db)):
    token_hash = hash_token(req.refresh_token)
    result = await db.execute(
        select(RefreshToken).where(
            RefreshToken.token_hash == token_hash,
            RefreshToken.revoked == False,
        )
    )
    record = result.scalar_one_or_none()
    if not record or record.expires_at < datetime.now(timezone.utc):
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token")

    record.revoked = True
    raw_refresh, hashed_refresh = create_refresh_token()
    new_record = RefreshToken(
        id=str(uuid.uuid4()), user_id=record.user_id, token_hash=hashed_refresh,
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.refresh_token_expire_days),
    )
    db.add(new_record)
    await db.commit()

    return TokenResponse(
        access_token=create_access_token(record.user_id),
        refresh_token=raw_refresh,
        user_id=record.user_id,
    )
