"""Application configuration for NEXUS AI Quantitative Trading Terminal."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[1]
REPO_ROOT = BACKEND_DIR.parent


class NexusSettings(BaseSettings):
    """Typed environment settings with safe local-first defaults.

    Live account modes (CENT, STANDARD) are locked by default and cannot be
    enabled without explicit configuration override and backend risk unlocks.
    """

    model_config = SettingsConfigDict(
        env_file=(str(REPO_ROOT / ".env"), str(BACKEND_DIR / ".env")),
        env_file_encoding="utf-8",
        case_sensitive=True,
        extra="ignore",
    )

    # --- NineRouter / OpenAI-Compatible LLM Gateway ---
    LLM_PROVIDER: str = "openai_compatible"
    LLM_BASE_URL: str = "http://127.0.0.1:20128/v1"
    LLM_API_KEY: SecretStr | None = None
    LLM_DEFAULT_MODEL: str = ""
    LLM_ORCHESTRATOR_MODEL: str = ""
    LLM_REASONING_MODEL: str = ""
    LLM_FAST_MODEL: str = ""
    LLM_SENTIMENT_MODEL: str = ""
    LLM_EVALUATION_MODEL: str = ""
    LLM_FALLBACK_MODEL: str = ""
    LLM_TIMEOUT_SECONDS: float = Field(default=60.0, gt=0.0, le=600.0)
    LLM_MAX_RETRIES: int = Field(default=2, ge=0, le=10)
    LLM_MAX_CONCURRENCY: int = Field(default=3, ge=1, le=32)
    LLM_DAILY_BUDGET_USD: float | None = Field(default=None, ge=0.0)
    LLM_ENABLED: bool = True

    # --- Server & Local Security ---
    NEXUS_HOST: str = "127.0.0.1"
    NEXUS_PORT: int = Field(default=8000, ge=1, le=65535)
    NEXUS_API_TOKEN: SecretStr | None = None
    NEXUS_LOG_LEVEL: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    NEXUS_ALLOWED_ORIGINS: str = "http://127.0.0.1:3000,http://localhost:3000"

    # --- Storage Paths ---
    NEXUS_DB_PATH: str = "data/nexus.db"
    NEXUS_PARQUET_DIR: str = "data/market"
    NEXUS_MODELS_DIR: str = "data/models"
    NEXUS_SECRETS_DIR: str = "data"

    # --- Mode Safety Locks (Live trading locked by default) ---
    ALLOW_LIVE_CENT: bool = False
    ALLOW_LIVE_STANDARD: bool = False

    # --- MetaTrader 5 (Windows Host Only) ---
    MT5_TERMINAL_PATH: str = ""
    MT5_LOGIN: str = ""
    MT5_PASSWORD: SecretStr | None = None
    MT5_SERVER: str = ""
    MT5_MAGIC_NUMBER: int = 20261225

    # --- Deterministic Risk Management Defaults ---
    RISK_DEFAULT_CAPITAL_USD: float = Field(default=15.0, gt=0.0)
    RISK_PER_TRADE_PCT: float = Field(default=0.5, gt=0.0, le=100.0)
    RISK_HARD_LIMIT_PCT: float = Field(default=1.0, gt=0.0, le=100.0)
    RISK_DAILY_LOSS_HALT_PCT: float = Field(default=2.0, gt=0.0, le=100.0)
    RISK_WEEKLY_LOSS_HALT_PCT: float = Field(default=5.0, gt=0.0, le=100.0)
    RISK_MAX_DRAWDOWN_HALT_PCT: float = Field(default=10.0, gt=0.0, le=100.0)
    RISK_MAX_SIMULTANEOUS_POSITIONS: int = Field(default=1, ge=1, le=50)
    RISK_MAX_NEW_TRADES_PER_DAY: int = Field(default=3, ge=1, le=200)
    RISK_MIN_NET_RR: float = Field(default=2.0, gt=0.0)

    @field_validator("LLM_DAILY_BUDGET_USD", mode="before")
    @classmethod
    def _empty_float_to_none(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value

    @field_validator("LLM_API_KEY", "NEXUS_API_TOKEN", "MT5_PASSWORD", mode="before")
    @classmethod
    def _empty_secret_to_none(cls, value: object) -> object:
        if value == "" or value is None:
            return None
        return value

    @field_validator("NEXUS_LOG_LEVEL", mode="before")
    @classmethod
    def _normalize_log_level(cls, value: object) -> object:
        if isinstance(value, str):
            return value.upper()
        return value

    def _resolve_path(self, raw_path: str) -> Path:
        path = Path(raw_path).expanduser()
        if path.is_absolute():
            return path
        return (BACKEND_DIR / path).resolve()

    @property
    def resolved_db_path(self) -> Path:
        return self._resolve_path(self.NEXUS_DB_PATH)

    @property
    def resolved_parquet_dir(self) -> Path:
        return self._resolve_path(self.NEXUS_PARQUET_DIR)

    @property
    def resolved_models_dir(self) -> Path:
        return self._resolve_path(self.NEXUS_MODELS_DIR)

    @property
    def resolved_secrets_dir(self) -> Path:
        return self._resolve_path(self.NEXUS_SECRETS_DIR)

    @property
    def api_token_path(self) -> Path:
        return self.resolved_secrets_dir / ".api_token"

    @property
    def master_key_path(self) -> Path:
        return self.resolved_secrets_dir / ".nexus.key"

    @property
    def encrypted_secrets_path(self) -> Path:
        return self.resolved_secrets_dir / "secrets.enc"

    @property
    def sqlite_url(self) -> str:
        return f"sqlite:///{self.resolved_db_path.as_posix()}"

    @property
    def allowed_origins_list(self) -> list[str]:
        return [origin.strip() for origin in self.NEXUS_ALLOWED_ORIGINS.split(",") if origin.strip()]

    @property
    def is_cent_locked(self) -> bool:
        return not self.ALLOW_LIVE_CENT

    @property
    def is_standard_locked(self) -> bool:
        return not self.ALLOW_LIVE_STANDARD

    def ensure_data_dirs(self) -> None:
        """Create local runtime data directories if they do not exist."""
        self.resolved_db_path.parent.mkdir(parents=True, exist_ok=True)
        self.resolved_parquet_dir.mkdir(parents=True, exist_ok=True)
        self.resolved_models_dir.mkdir(parents=True, exist_ok=True)
        self.resolved_secrets_dir.mkdir(parents=True, exist_ok=True)

    def resolve_model_for_role(self, role: str) -> str:
        """Return configured model ID for a logical role with safe fallback chain."""
        role_map = {
            "orchestrator": self.LLM_ORCHESTRATOR_MODEL,
            "reasoning": self.LLM_REASONING_MODEL,
            "fast": self.LLM_FAST_MODEL,
            "sentiment": self.LLM_SENTIMENT_MODEL,
            "evaluation": self.LLM_EVALUATION_MODEL,
            "default": self.LLM_DEFAULT_MODEL,
            "fallback": self.LLM_FALLBACK_MODEL,
        }
        key = role.lower().strip()
        for candidate in (role_map.get(key, ""), self.LLM_DEFAULT_MODEL, self.LLM_FALLBACK_MODEL):
            if candidate:
                return candidate
        return ""

    def redacted_summary(self) -> dict[str, object]:
        """Return a safe configuration snapshot without exposing raw secrets."""
        return {
            "llm_provider": self.LLM_PROVIDER,
            "llm_base_url": self.LLM_BASE_URL,
            "llm_api_key_configured": self.LLM_API_KEY is not None,
            "llm_enabled": self.LLM_ENABLED,
            "llm_default_model": self.LLM_DEFAULT_MODEL,
            "nexus_host": self.NEXUS_HOST,
            "nexus_port": self.NEXUS_PORT,
            "nexus_db_path": str(self.resolved_db_path),
            "nexus_parquet_dir": str(self.resolved_parquet_dir),
            "nexus_models_dir": str(self.resolved_models_dir),
            "nexus_log_level": self.NEXUS_LOG_LEVEL,
            "allowed_origins": self.allowed_origins_list,
            "cent_locked": self.is_cent_locked,
            "standard_locked": self.is_standard_locked,
            "mt5_server": self.MT5_SERVER,
            "mt5_login_configured": bool(self.MT5_LOGIN),
            "mt5_password_configured": self.MT5_PASSWORD is not None,
            "mt5_magic_number": self.MT5_MAGIC_NUMBER,
            "risk_default_capital_usd": self.RISK_DEFAULT_CAPITAL_USD,
            "risk_per_trade_pct": self.RISK_PER_TRADE_PCT,
            "risk_hard_limit_pct": self.RISK_HARD_LIMIT_PCT,
            "risk_daily_loss_halt_pct": self.RISK_DAILY_LOSS_HALT_PCT,
            "risk_weekly_loss_halt_pct": self.RISK_WEEKLY_LOSS_HALT_PCT,
            "risk_max_drawdown_halt_pct": self.RISK_MAX_DRAWDOWN_HALT_PCT,
            "risk_max_simultaneous_positions": self.RISK_MAX_SIMULTANEOUS_POSITIONS,
            "risk_max_new_trades_per_day": self.RISK_MAX_NEW_TRADES_PER_DAY,
            "risk_min_net_rr": self.RISK_MIN_NET_RR,
        }


@lru_cache(maxsize=1)
def get_settings() -> NexusSettings:
    """Return cached singleton NexusSettings instance."""
    return NexusSettings()


def clear_settings_cache() -> None:
    """Clear the cached settings singleton (useful for tests)."""
    get_settings.cache_clear()
