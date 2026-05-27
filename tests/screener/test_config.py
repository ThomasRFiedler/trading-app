import os
import pytest
from screener.config import load_config, ScreenerConfig


def test_load_config_returns_dataclass_with_defaults(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    cfg = load_config()
    assert isinstance(cfg, ScreenerConfig)
    assert cfg.screener_client_id == 2
    assert cfg.volume_oi_ratio_threshold == 3.0
    assert cfg.min_volume == 500
    assert cfg.min_oi == 200
    assert cfg.min_premium == 10000.0
    assert cfg.max_dte == 45
    assert cfg.strike_band_pct == 0.10
    assert cfg.max_contracts_per_ticker == 30
    assert cfg.scan_interval_min == 15
    assert cfg.alert_cooldown_min == 60
    assert cfg.rearm_scans == 3
    assert cfg.screener_enabled is True


def test_screener_enabled_false_when_env_set(monkeypatch):
    monkeypatch.setenv("SCREENER_ENABLED", "false")
    cfg = load_config()
    assert cfg.screener_enabled is False
