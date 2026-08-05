"""Central configuration, loaded from environment / .env file.

The app is designed to boot safely with an empty config: no Telegram
token means alerts are logged but not sent; `paper` trade mode means no
real money can move. You only add credentials as you turn features on.
"""
from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    # ── Telegram ──────────────────────────────────────────────
    telegram_bot_token: str = ""
    telegram_chat_id: str = ""
    public_base_url: str = ""
    webhook_secret: str = "change-me-to-a-long-random-string"

    # ── Trading mode ──────────────────────────────────────────
    trade_mode: str = "paper"  # "paper" | "live"

    # ── Strategy thresholds ───────────────────────────────────
    min_edge: float = 0.08
    safety_buffer: float = 0.05
    max_spread: float = 0.06
    min_liquidity_usd: float = 100.0
    max_hko_staleness_sec: int = 3600
    approval_timeout_sec: int = 180
    default_size_usd: float = 50.0
    max_size_usd: float = 50.0
    model_sigma_c: float = 1.5
    check_interval_sec: int = 300

    # ── Polymarket (live only) ────────────────────────────────
    polymarket_private_key: str = ""
    polymarket_api_key: str = ""
    polymarket_api_secret: str = ""
    polymarket_api_passphrase: str = ""

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    @property
    def is_live(self) -> bool:
        return self.trade_mode.lower() == "live"

    @property
    def effective_size_usd(self) -> float:
        return min(self.default_size_usd, self.max_size_usd)


@lru_cache
def get_settings() -> Settings:
    return Settings()
