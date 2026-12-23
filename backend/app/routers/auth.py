"""
Auth Router — Password-based JWT authentication for teacher dashboard.
"""

import hmac
import logging
from datetime import datetime, timedelta, timezone

import bcrypt
from fastapi import APIRouter, HTTPException, Request
from jose import JWTError, jwt
from pydantic import BaseModel, Field

from app.config import get_settings
from app.limiter import limiter

logger = logging.getLogger("indic-chat.auth")
router = APIRouter()


class LoginRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


def _verify_teacher_password(password: str, settings) -> bool:
    """Verify teacher password using bcrypt hash (preferred) or dev-only constant-time compare."""
    pw_bytes = password.encode("utf-8")

    if settings.TEACHER_PASSWORD_HASH:
        if len(pw_bytes) > 72:
            return False
        try:
            return bcrypt.checkpw(pw_bytes, settings.TEACHER_PASSWORD_HASH.encode("utf-8"))
        except ValueError:
            logger.error("Invalid TEACHER_PASSWORD_HASH format.")
            raise HTTPException(status_code=503, detail="Teacher authentication is misconfigured.")

    if settings.APP_ENV.lower() == "development" and settings.TEACHER_PASSWORD:
        return hmac.compare_digest(pw_bytes, settings.TEACHER_PASSWORD.encode("utf-8"))

    raise HTTPException(
        status_code=503,
        detail="Teacher authentication is not configured. Set TEACHER_PASSWORD_HASH.",
    )


@router.post("/auth/login")
@limiter.limit(get_settings().AUTH_RATE_LIMIT)
async def login(request: Request, req: LoginRequest):
    """Authenticate teacher with password, return JWT."""
    settings = get_settings()
    if not _verify_teacher_password(req.password, settings):
        raise HTTPException(status_code=401, detail="Invalid password")

    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.JWT_EXPIRE_MINUTES)
    payload = {"sub": "teacher", "exp": expire}
    token = jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)

    return TokenResponse(
        access_token=token,
        expires_in=settings.JWT_EXPIRE_MINUTES * 60,
    )


async def require_teacher(request: Request):
    """Dependency: verify JWT token for protected routes."""
    settings = get_settings()
    auth = request.headers.get("Authorization", "")
    if not auth.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing authorization token")

    token = auth[7:]
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[settings.JWT_ALGORITHM])
        if payload.get("sub") != "teacher":
            raise HTTPException(status_code=403, detail="Not authorized")
    except JWTError:
        raise HTTPException(status_code=401, detail="Invalid or expired token")
