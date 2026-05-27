import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass
class ScreenerConfig:
    telegram_bot_token: str
    telegram_chat_id: str
    ib_host: str
    ib_port: int
    screener_client_id: int
    watchlist_file: str
    volume_oi_ratio_threshold: float
    min_volume: int
    min_oi: int
    min_premium: float
    max_dte: int
    strike_band_pct: float
    max_contracts_per_ticker: int
    scan_interval_min: int
    alert_cooldown_min: int
    rearm_scans: int
    screener_enabled: bool


def load_config() -> ScreenerConfig:
    return ScreenerConfig(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        ib_host=os.getenv("IB_HOST", "127.0.0.1"),
        ib_port=int(os.getenv("IB_PORT", "4002")),
        screener_client_id=int(os.getenv("SCREENER_CLIENT_ID", "2")),
        watchlist_file=os.getenv("WATCHLIST_FILE", "watchlist.json"),
        volume_oi_ratio_threshold=float(os.getenv("VOLUME_OI_RATIO_THRESHOLD", "3.0")),
        min_volume=int(os.getenv("MIN_VOLUME", "500")),
        min_oi=int(os.getenv("MIN_OI", "200")),
        min_premium=float(os.getenv("MIN_PREMIUM", "10000")),
        max_dte=int(os.getenv("MAX_DTE", "45")),
        strike_band_pct=float(os.getenv("STRIKE_BAND_PCT", "0.10")),
        max_contracts_per_ticker=int(os.getenv("MAX_CONTRACTS_PER_TICKER", "30")),
        scan_interval_min=int(os.getenv("SCAN_INTERVAL_MIN", "15")),
        alert_cooldown_min=int(os.getenv("ALERT_COOLDOWN_MIN", "60")),
        rearm_scans=int(os.getenv("REARM_SCANS", "3")),
        screener_enabled=os.getenv("SCREENER_ENABLED", "true").lower() == "true",
    )
