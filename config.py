"""Configuration management for ZamPredict.

Configuration is environment-driven (12-factor). Three concrete profiles are
exposed - development, production and testing - all sharing a common base.
PostgreSQL is a hard requirement: the platform relies on server-side window
functions, JSONB columns, partial indexes and GIN indexes that SQLite cannot
express.
"""

from __future__ import annotations

import os
from datetime import timedelta
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

load_dotenv(BASE_DIR / ".env")


def _bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "t", "yes", "y", "on"}


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


def _path(name: str, default: str) -> Path:
    value = Path(os.environ.get(name, default))
    return value if value.is_absolute() else (BASE_DIR / value)


def _mail_password(name: str = "MAIL_PASSWORD") -> str:
    """Read an SMTP password, healing the most common paste error.

    Google displays an App Password as four groups of four characters
    ("abcd efgh ijkl mnop"). Pasted verbatim into `.env` the spaces travel with
    it and Gmail answers `535 Username and Password not accepted`, which reads
    to the user as "my password is wrong". Internal whitespace is therefore
    collapsed *only* when what remains is exactly a 16-character alphanumeric
    App Password, so a genuine passphrase containing spaces on some other SMTP
    provider is left untouched. Surrounding whitespace is always trimmed.
    """
    trimmed = os.environ.get(name, "").strip()
    condensed = "".join(trimmed.split())
    if condensed != trimmed and len(condensed) == 16 and condensed.isalnum():
        return condensed
    return trimmed


class ConfigurationError(RuntimeError):
    """Raised when the runtime configuration cannot satisfy a hard requirement."""


class BaseConfig:
    """Settings shared by every runtime profile."""

    # ----- Identity ------------------------------------------------------
    APP_NAME = "ZamPredict"
    APP_TAGLINE = "Predictive analytics for Zambian small and medium enterprises"
    APP_VERSION = "2.0.0"
    ORG_NAME = "ZamPredict Analytics"
    DEFAULT_CURRENCY = "ZMW"
    DEFAULT_CURRENCY_SYMBOL = "K"
    DEFAULT_TIMEZONE = "Africa/Lusaka"

    # ----- Core Flask ----------------------------------------------------
    SECRET_KEY = os.environ.get("SECRET_KEY", "dev-only-secret-do-not-use-in-production")
    JSON_SORT_KEYS = False
    TEMPLATES_AUTO_RELOAD = False
    MAX_CONTENT_LENGTH = 32 * 1024 * 1024  # 32 MB ceiling on uploads
    PREFERRED_URL_SCHEME = "http"

    # ----- Database ------------------------------------------------------
    SQLALCHEMY_DATABASE_URI = os.environ.get("DATABASE_URL", "")
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    SQLALCHEMY_ECHO = False
    SQLALCHEMY_ENGINE_OPTIONS = {
        "pool_size": _int("DB_POOL_SIZE", 10),
        "max_overflow": _int("DB_MAX_OVERFLOW", 20),
        "pool_recycle": 1800,
        "pool_pre_ping": True,
        "pool_timeout": 30,
    }

    # ----- Session & auth ------------------------------------------------
    SESSION_TIMEOUT_MINUTES = _int("SESSION_TIMEOUT_MINUTES", 45)
    PERMANENT_SESSION_LIFETIME = timedelta(minutes=_int("SESSION_TIMEOUT_MINUTES", 45))
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", False)
    REMEMBER_COOKIE_DURATION = timedelta(days=14)
    REMEMBER_COOKIE_HTTPONLY = True
    REMEMBER_COOKIE_SAMESITE = "Lax"
    WTF_CSRF_ENABLED = True
    WTF_CSRF_TIME_LIMIT = None
    PASSWORD_MIN_LENGTH = 10
    MAX_FAILED_LOGINS = 6
    ACCOUNT_LOCKOUT_MINUTES = 15
    PASSWORD_RESET_TTL_MINUTES = 60
    EMAIL_VERIFICATION_TTL_HOURS = 48

    # ----- Rate limiting & cache -----------------------------------------
    RATELIMIT_STORAGE_URI = os.environ.get("RATELIMIT_STORAGE_URI", "memory://")
    RATELIMIT_DEFAULT = "600 per hour;60 per minute"
    RATELIMIT_HEADERS_ENABLED = True
    CACHE_TYPE = os.environ.get("CACHE_TYPE", "SimpleCache")
    CACHE_DEFAULT_TIMEOUT = _int("CACHE_DEFAULT_TIMEOUT", 120)

    # ----- Filesystem ----------------------------------------------------
    VAR_DIR = _path("VAR_DIR", "var")
    UPLOAD_DIR = _path("UPLOAD_DIR", "var/uploads")
    EXPORT_DIR = _path("EXPORT_DIR", "var/exports")
    MODEL_REGISTRY_DIR = _path("MODEL_REGISTRY_DIR", "var/models")
    LOG_DIR = _path("LOG_DIR", "var/logs")
    ALLOWED_UPLOAD_EXTENSIONS = {"csv", "xlsx", "xls", "tsv"}

    # ----- Mail ----------------------------------------------------------
    MAIL_SERVER = os.environ.get("MAIL_SERVER", "smtp.gmail.com")
    MAIL_PORT = _int("MAIL_PORT", 587)
    MAIL_USE_TLS = _bool("MAIL_USE_TLS", True)
    MAIL_USE_SSL = _bool("MAIL_USE_SSL", False)
    MAIL_USERNAME = os.environ.get("MAIL_USERNAME", "").strip()
    MAIL_PASSWORD = _mail_password()
    MAIL_DEFAULT_SENDER = os.environ.get(
        "MAIL_DEFAULT_SENDER", "ZamPredict <no-reply@zampredict.zm>"
    ).strip()
    # Suppression defaults to "on" only while there are no credentials to use.
    # The previous unconditional default of True meant a user could fill in a
    # correct MAIL_USERNAME/MAIL_PASSWORD pair and still have every message
    # silently swallowed, with the UI reporting success — indistinguishable
    # from a working configuration. Credentials present now imply intent to
    # send; MAIL_SUPPRESS_SEND=true in `.env` still forces console-only mail.
    MAIL_SUPPRESS_SEND = _bool("MAIL_SUPPRESS_SEND", not (MAIL_USERNAME and MAIL_PASSWORD))

    # ----- Mobile money (PawaPay) -----------------------------------------
    # Swapping sandbox for live is purely an .env change: set the environment
    # and paste the live bearer token. With no token the client runs its own
    # simulator, so checkout stays demonstrable offline.
    PAWAPAY_ENVIRONMENT = os.environ.get("PAWAPAY_ENVIRONMENT", "sandbox").strip().lower()
    PAWAPAY_API_TOKEN = os.environ.get("PAWAPAY_API_TOKEN", "").strip()
    PAWAPAY_CALLBACK_URL = os.environ.get("PAWAPAY_CALLBACK_URL", "").strip()
    PAWAPAY_ENABLED = _bool("PAWAPAY_ENABLED", True)

    # ----- Analytics & ML -------------------------------------------------
    FORECAST_HORIZON_DEFAULT = _int("FORECAST_HORIZON_DEFAULT", 90)
    FORECAST_HORIZON_MAX = 365
    FORECAST_KERNEL = os.environ.get("FORECAST_KERNEL", "auto").lower()
    MODEL_RETRAIN_INTERVAL_DAYS = _int("MODEL_RETRAIN_INTERVAL_DAYS", 7)
    MIN_RECORDS_FOR_FORECAST = 30
    MIN_RECORDS_FOR_VIABILITY = 14
    CROSS_VALIDATION_FOLDS = 4
    ANOMALY_CONTAMINATION = 0.045
    PAGE_SIZE_DEFAULT = 25
    PAGE_SIZE_MAX = 200

    @classmethod
    def init_app(cls, app) -> None:
        for directory in (
            cls.VAR_DIR,
            cls.UPLOAD_DIR,
            cls.EXPORT_DIR,
            cls.MODEL_REGISTRY_DIR,
            cls.LOG_DIR,
        ):
            Path(directory).mkdir(parents=True, exist_ok=True)
        cls._validate_database_uri(app.config.get("SQLALCHEMY_DATABASE_URI", ""))

    @staticmethod
    def _validate_database_uri(uri: str) -> None:
        if not uri:
            raise ConfigurationError(
                "DATABASE_URL is not set. ZamPredict requires PostgreSQL 14+.\n"
                "Example: postgresql+psycopg2://zampredict:secret@localhost:5432/zampredict"
            )
        if not uri.startswith("postgresql"):
            raise ConfigurationError(
                f"Unsupported database backend in DATABASE_URL ({uri.split('://')[0]}://...). "
                "ZamPredict requires PostgreSQL; the schema uses JSONB, partial indexes "
                "and window functions that other engines do not provide."
            )


class DevelopmentConfig(BaseConfig):
    ENV_NAME = "development"
    DEBUG = True
    TESTING = False
    TEMPLATES_AUTO_RELOAD = True
    SQLALCHEMY_ECHO = _bool("SQLALCHEMY_ECHO", False)
    # Mail suppression is inherited from BaseConfig: off as soon as SMTP
    # credentials exist. Development used to force it on regardless, so a
    # correctly configured developer machine still sent nothing.
    RATELIMIT_ENABLED = _bool("RATELIMIT_ENABLED", False)


class ProductionConfig(BaseConfig):
    ENV_NAME = "production"
    DEBUG = False
    TESTING = False
    SESSION_COOKIE_SECURE = _bool("SESSION_COOKIE_SECURE", True)
    PREFERRED_URL_SCHEME = "https"
    RATELIMIT_ENABLED = True

    @classmethod
    def init_app(cls, app) -> None:
        super().init_app(app)
        if cls.SECRET_KEY.startswith("dev-only-secret"):
            raise ConfigurationError(
                "SECRET_KEY must be set to a strong random value in production."
            )


class TestingConfig(BaseConfig):
    ENV_NAME = "testing"
    DEBUG = False
    TESTING = True
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    MAIL_SUPPRESS_SEND = True
    SQLALCHEMY_DATABASE_URI = os.environ.get(
        "TEST_DATABASE_URL",
        os.environ.get("DATABASE_URL", "") + "_test"
        if os.environ.get("DATABASE_URL")
        else "",
    )
    SQLALCHEMY_ENGINE_OPTIONS = {"pool_pre_ping": True}
    MIN_RECORDS_FOR_FORECAST = 10
    MIN_RECORDS_FOR_VIABILITY = 5


CONFIG_PROFILES = {
    "development": DevelopmentConfig,
    "dev": DevelopmentConfig,
    "production": ProductionConfig,
    "prod": ProductionConfig,
    "testing": TestingConfig,
    "test": TestingConfig,
}


def resolve_config(name: str | None = None):
    """Return the configuration class for `name`, defaulting to APP_ENV."""
    key = (name or os.environ.get("APP_ENV") or "development").strip().lower()
    if key not in CONFIG_PROFILES:
        raise ConfigurationError(
            f"Unknown configuration profile '{key}'. "
            f"Valid profiles: {', '.join(sorted(set(CONFIG_PROFILES)))}"
        )
    return CONFIG_PROFILES[key]
