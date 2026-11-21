"""Central configuration for the Prepwise backend.

All secrets and tunables are read from environment variables (backend/.env).
Never hardcode API keys here.
"""
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

# Load backend/.env (do not fail if missing; env vars may be provided directly)
load_dotenv(BASE_DIR / ".env")


def _env(name: str, default: str = "") -> str:
    value = os.getenv(name, default)
    return value.strip() if isinstance(value, str) else value


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default


class Settings:
    # --- Gemini / provider ---
    GEMINI_API_KEY: str = _env("GEMINI_API_KEY")
    # Default conversational model. Verified against the installed SDK / account
    # via models.list() + a live generateContent probe (2026-11-18).
    # Override with GEMINI_CHAT_MODEL in backend/.env.
    GEMINI_CHAT_MODEL: str = _env("GEMINI_CHAT_MODEL", "gemini-3.5-flash")
    # Cheap/fast model used for auxiliary tasks (titles, summarisation of memory).
    GEMINI_FAST_MODEL: str = _env("GEMINI_FAST_MODEL", "gemini-3.5-flash-lite")
    # Embedding model used for RAG.
    GEMINI_EMBEDDING_MODEL: str = _env("GEMINI_EMBEDDING_MODEL", "gemini-embedding-001")
    # Explicit, verified fallback chain (comma separated). These are used only
    # when the primary model fails with an availability/quota error. They are
    # configured here (never switched silently to an unlisted model).
    GEMINI_FALLBACK_MODELS: str = _env(
        "GEMINI_FALLBACK_MODELS", "gemini-3.5-flash-lite,gemini-3.8-flash"
    )
    # Legacy single fallback (kept for backward compatibility; appended to chain).
    GEMINI_FALLBACK_MODEL: str = _env("GEMINI_FALLBACK_MODEL", "")

    # --- Reliability ---
    # Per-request timeout for SDK calls, in milliseconds.
    REQUEST_TIMEOUT_MS: int = _env_int("GEMINI_TIMEOUT_MS", 60000)
    # Legacy seconds value (kept for any code that still reads it).
    REQUEST_TIMEOUT_SECONDS: int = _env_int("GEMINI_TIMEOUT_SECONDS", 60)
    # How many times OUR provider retries a single model on a retryable error.
    MAX_RETRIES: int = _env_int("GEMINI_MAX_RETRIES", 1)
    RETRY_BASE_DELAY: float = float(_env("GEMINI_RETRY_BASE_DELAY", "0.8"))
    # SDK-internal retry attempts. Kept at 1 (disabled) so the SDK does not
    # silently retry 503s for tens of seconds; our provider controls failover.
    SDK_MAX_ATTEMPTS: int = _env_int("GEMINI_SDK_MAX_ATTEMPTS", 1)

    # --- Database ---
    DATABASE_URL: str = _env(
        "DATABASE_URL", f"sqlite:///{(BASE_DIR / 'prepwise.db').as_posix()}"
    )

    # --- Uploads / documents ---
    UPLOAD_DIR: Path = BASE_DIR / "storage" / "documents"
    MAX_FILE_SIZE_BYTES: int = _env_int("MAX_FILE_SIZE_MB", 20) * 1024 * 1024

    # --- RAG ---
    CHUNK_SIZE: int = _env_int("CHUNK_SIZE", 900)
    CHUNK_OVERLAP: int = _env_int("CHUNK_OVERLAP", 150)
    RAG_TOP_K: int = _env_int("RAG_TOP_K", 5)
    # Minimum cosine similarity for a chunk to be considered relevant.
    RAG_MIN_SCORE: float = float(_env("RAG_MIN_SCORE", "0.25"))

    @staticmethod
    def fallback_models_list() -> list:
        """Return the de-duplicated, ordered fallback model chain."""
        raw = [m.strip() for m in Settings.GEMINI_FALLBACK_MODELS.split(",") if m.strip()]
        legacy = Settings.GEMINI_FALLBACK_MODEL.strip()
        if legacy:
            raw.append(legacy)
        seen = set()
        out = []
        for m in raw:
            if m and m not in seen:
                seen.add(m)
                out.append(m)
        return out

    # --- CORS ---
    CORS_ORIGINS = [
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:5174",
        "http://127.0.0.1:5174",
    ]

    @staticmethod
    def configure_logging() -> None:
        logging.basicConfig(
            level=logging.INFO,
            format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        )


settings = Settings()
settings.configure_logging()
settings.UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

logger = logging.getLogger("prepwise")