"""Security unit tests for configuration, auth, and request validation."""

import sys
import types
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import bcrypt
import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from jose import jwt
from pydantic import ValidationError
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded
from starlette.requests import Request

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

# Allow lightweight test execution without installing multi-GB ML dependencies.
if "app.services.translation" not in sys.modules:
    try:
        import torch  # noqa: F401
    except ModuleNotFoundError:
        fake_translation = types.ModuleType("app.services.translation")
        fake_translation.get_translation_service = lambda: MagicMock()
        sys.modules["app.services.translation"] = fake_translation

from app.config import Settings, get_settings
from app.limiter import limiter
from app.models.database import get_db
from app.routers import auth as auth_router
from app.routers import chat as chat_router
from app.routers.auth import _verify_teacher_password, require_teacher
from app.routers.chat import ChatRequest


def _make_request(headers: dict[str, str] | None = None) -> Request:
    raw_headers = [
        (k.lower().encode("latin-1"), v.encode("latin-1"))
        for k, v in (headers or {}).items()
    ]
    return Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/login",
            "headers": raw_headers,
            "client": ("127.0.0.1", 12345),
        }
    )


def test_production_requires_strong_jwt_secret_and_bcrypt_hash():
    with pytest.raises(ValidationError):
        Settings(_env_file=None, APP_ENV="production", JWT_SECRET="change-this-to-a-random-secret-key")

    with pytest.raises(ValidationError):
        Settings(_env_file=None, APP_ENV="production", JWT_SECRET="short-secret")

    with pytest.raises(ValidationError):
        Settings(
            _env_file=None,
            APP_ENV="production",
            JWT_SECRET="a" * 40,
            TEACHER_PASSWORD="plaintext-not-allowed",
        )

    pw_hash = bcrypt.hashpw(b"s3cure-pass", bcrypt.gensalt()).decode("utf-8")
    cfg = Settings(
        _env_file=None,
        APP_ENV="production",
        JWT_SECRET="a" * 40,
        TEACHER_PASSWORD_HASH=pw_hash,
    )
    assert cfg.TEACHER_PASSWORD_HASH == pw_hash


def test_dev_replaces_placeholder_jwt_secret_with_ephemeral_secret():
    cfg1 = Settings(_env_file=None, APP_ENV="development", JWT_SECRET="change-this-to-a-random-secret-key")
    cfg2 = Settings(_env_file=None, APP_ENV="development", JWT_SECRET="")
    assert cfg1.JWT_SECRET not in {"", "change-this-to-a-random-secret-key"}
    assert len(cfg1.JWT_SECRET) >= 32
    assert cfg1.JWT_SECRET != cfg2.JWT_SECRET


def test_verify_teacher_password_bcrypt_and_dev_fallback():
    pw_hash = bcrypt.hashpw(b"correct-horse", bcrypt.gensalt()).decode("utf-8")
    cfg = SimpleNamespace(
        APP_ENV="production",
        TEACHER_PASSWORD_HASH=pw_hash,
        TEACHER_PASSWORD="ignored-in-production",
    )
    assert _verify_teacher_password("correct-horse", cfg) is True
    assert _verify_teacher_password("wrong-password", cfg) is False
    assert _verify_teacher_password("a" * 80, cfg) is False

    dev_cfg = SimpleNamespace(
        APP_ENV="development",
        TEACHER_PASSWORD_HASH=None,
        TEACHER_PASSWORD="dev-only-password",
    )
    assert _verify_teacher_password("dev-only-password", dev_cfg) is True
    assert _verify_teacher_password("nope", dev_cfg) is False

    unconfigured = SimpleNamespace(
        APP_ENV="development",
        TEACHER_PASSWORD_HASH=None,
        TEACHER_PASSWORD=None,
    )
    with pytest.raises(HTTPException) as exc:
        _verify_teacher_password("anything", unconfigured)
    assert exc.value.status_code == 503


def test_login_and_require_teacher_roundtrip(monkeypatch):
    pw_hash = bcrypt.hashpw(b"my-pass", bcrypt.gensalt()).decode("utf-8")
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("JWT_SECRET", "x" * 48)
    monkeypatch.setenv("TEACHER_PASSWORD_HASH", pw_hash)
    get_settings.cache_clear()

    app = FastAPI()
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    app.include_router(auth_router.router, prefix="/api")
    limiter.reset()

    try:
        client = TestClient(app)

        resp = client.post("/api/auth/login", json={"password": "my-pass"})
        assert resp.status_code == 200
        token = resp.json()["access_token"]
        assert resp.json()["token_type"] == "bearer"

        # Valid token succeeds
        import asyncio
        asyncio.run(require_teacher(_make_request({"Authorization": f"Bearer {token}"})))

        # Missing token fails with 401
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_teacher(_make_request()))
        assert exc.value.status_code == 401

        # Wrong password fails with 401
        bad_resp = client.post("/api/auth/login", json={"password": "wrong"})
        assert bad_resp.status_code == 401

        # Wrong subject fails with 403
        bad_sub = jwt.encode(
            {"sub": "student", "exp": datetime.now(timezone.utc) + timedelta(minutes=5)},
            "x" * 48,
            algorithm="HS256",
        )
        with pytest.raises(HTTPException) as exc:
            asyncio.run(require_teacher(_make_request({"Authorization": f"Bearer {bad_sub}"})))
        assert exc.value.status_code == 403
    finally:
        limiter.reset()
        get_settings.cache_clear()


def test_chat_request_message_bounds():
    with pytest.raises(ValidationError):
        ChatRequest(student_id=1, message="")
    with pytest.raises(ValidationError):
        ChatRequest(student_id=1, message="a" * 4001)
    assert ChatRequest(student_id=1, message="Hello").message == "Hello"


def test_chat_returns_404_for_missing_student():
    fake_result = MagicMock()
    fake_result.scalar_one_or_none.return_value = None
    fake_db = AsyncMock()
    fake_db.execute.return_value = fake_result

    async def override_get_db():
        yield fake_db

    app = FastAPI()
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)
    app.include_router(chat_router.router, prefix="/api")
    app.dependency_overrides[get_db] = override_get_db
    limiter.reset()

    try:
        client = TestClient(app)
        resp = client.post("/api/chat", json={"student_id": 999, "message": "Hello"})
        assert resp.status_code == 404

        stream_resp = client.post("/api/chat/stream", json={"student_id": 999, "message": "Hello"})
        assert stream_resp.status_code == 404

        bad_resp = client.post("/api/chat", json={"student_id": 1, "message": ""})
        assert bad_resp.status_code == 422
    finally:
        limiter.reset()
