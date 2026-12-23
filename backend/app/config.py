"""
Indic-Chat Configuration — Pydantic Settings
Loads from .env file with sensible defaults and fail-closed production checks.
"""

import logging
import secrets
from functools import lru_cache
from typing import Optional
from urllib.parse import urlparse

from pydantic import model_validator
from pydantic_settings import BaseSettings

logger = logging.getLogger("indic-chat.config")

_PLACEHOLDER_JWT_SECRETS = {"", "change-this-to-a-random-secret-key"}


class Settings(BaseSettings):
    """Application settings loaded from environment variables."""

    # --- LLM Provider ---
    LLM_PROVIDER: str = "ollama"
    OLLAMA_MODEL: str = "gemma4:e2b"
    OLLAMA_BASE_URL: str = "http://localhost:11434"

    OPENROUTER_API_KEY: Optional[str] = None
    OPENROUTER_MODEL: str = "meta-llama/llama-3.2-3b-instruct:free"
    OPENROUTER_BASE_URL: str = "https://openrouter.ai/api/v1"

    GROQ_API_KEY: Optional[str] = None
    GROQ_MODEL: str = "llama-3.3-70b-versatile"
    GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"

    # --- Teacher Dashboard Auth ---
    TEACHER_PASSWORD_HASH: Optional[str] = None
    # Development-only fallback; ignored when APP_ENV != "development".
    TEACHER_PASSWORD: Optional[str] = None
    JWT_SECRET: str = ""
    JWT_ALGORITHM: str = "HS256"
    JWT_EXPIRE_MINUTES: int = 480

    # --- Database ---
    SQLITE_DB_URL: str = "sqlite+aiosqlite:///./data/indic_chat.db"

    # --- RAG ---
    CHROMA_DB_PATH: str = "./data/chroma_db"
    EMBEDDING_MODEL: str = "BAAI/bge-small-en-v1.5"
    EMBEDDING_MODEL_MULTILINGUAL: str = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
    RAG_TOP_K: int = 5
    CHUNK_SIZE: int = 500
    CHUNK_OVERLAP: int = 50

    # --- AI4Bharat ---
    INDICLID_MODEL_PATH: str = "./models/indiclid"
    INDICTRANS2_EN_INDIC_MODEL: str = "ai4bharat/indictrans2-en-indic-dist-200M"
    INDICTRANS2_INDIC_EN_MODEL: str = "ai4bharat/indictrans2-indic-en-dist-200M"
    # Pinned Hugging Face commit SHAs for reproducible, tamper-resistant loads.
    INDICTRANS2_EN_INDIC_REVISION: str = "2cfd0a20057756d756bf3e53528f492afc52f91a"
    INDICTRANS2_INDIC_EN_REVISION: str = "d66a2122ad6d28184f3dc3797b652bd80ae3f65f"
    TRUST_REMOTE_CODE: bool = True
    INDICTRANS2_ALLOWED_REPOS: list[str] = [
        "ai4bharat/indictrans2-en-indic-dist-200M",
        "ai4bharat/indictrans2-indic-en-dist-200M",
    ]

    # --- Ingestion Limits ---
    MAX_PDF_BYTES: int = 50 * 1024 * 1024  # 50 MB
    MAX_PDF_PAGES: int = 500

    # --- Rate Limiting ---
    RATE_LIMIT: str = "10/minute"
    AUTH_RATE_LIMIT: str = "5/minute"

    # --- App ---
    APP_ENV: str = "development"
    DEMO_MODE: bool = True
    CORS_ORIGINS: list[str] = ["http://localhost:5173", "http://localhost:3000"]

    # --- Supported Languages ---
    # IndicTrans2 language codes
    SUPPORTED_LANGUAGES: list[str] = [
        "asm_Beng", "ben_Beng", "brx_Deva", "doi_Deva", "eng_Latn",
        "gom_Deva", "guj_Gujr", "hin_Deva", "kan_Knda", "kas_Arab",
        "kas_Deva", "mai_Deva", "mal_Mlym", "mni_Beng", "mni_Mtei",
        "mar_Deva", "npi_Deva", "ory_Orya", "pan_Guru", "san_Deva",
        "sat_Olck", "snd_Arab", "snd_Deva", "tam_Taml", "tel_Telu",
        "urd_Arab",
    ]

    model_config = {"env_file": ".env", "env_file_encoding": "utf-8", "extra": "ignore"}

    @model_validator(mode="after")
    def validate_security_settings(self) -> "Settings":
        is_dev = self.APP_ENV.lower() == "development"

        if self.JWT_SECRET in _PLACEHOLDER_JWT_SECRETS:
            if not is_dev:
                raise ValueError(
                    "JWT_SECRET must be set to a strong random value when APP_ENV != 'development'."
                )
            self.JWT_SECRET = secrets.token_urlsafe(32)
            logger.warning(
                "JWT_SECRET is unset/placeholder in development; generated an ephemeral secret for this process."
            )
        elif not is_dev and len(self.JWT_SECRET) < 32:
            raise ValueError(
                "JWT_SECRET must be at least 32 characters long when APP_ENV != 'development'."
            )

        if not is_dev:
            if not self.TEACHER_PASSWORD_HASH or not self.TEACHER_PASSWORD_HASH.startswith("$2"):
                raise ValueError(
                    "TEACHER_PASSWORD_HASH must be set to a valid bcrypt hash when APP_ENV != 'development'."
                )
        elif not self.TEACHER_PASSWORD_HASH and not self.TEACHER_PASSWORD:
            logger.warning(
                "Neither TEACHER_PASSWORD_HASH nor TEACHER_PASSWORD is set; teacher login will return 503."
            )

        for field_name in ("OLLAMA_BASE_URL", "OPENROUTER_BASE_URL", "GROQ_BASE_URL"):
            url = getattr(self, field_name)
            parsed = urlparse(url)
            if parsed.scheme not in {"http", "https"} or not parsed.netloc:
                raise ValueError(f"{field_name} must be a valid http(s) URL.")

        return self


@lru_cache()
def get_settings() -> Settings:
    """Get cached settings instance."""
    return Settings()
