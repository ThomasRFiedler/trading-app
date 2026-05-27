from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch
import pytest
from screener.config import ScreenerConfig
from screener.options import _filter_contracts, _build_option_contracts


def _cfg(**overrides) -> ScreenerConfig:
    defaults = dict(
        telegram_bot_token="", telegram_chat_id="",
        ib_host="127.0.0.1", ib_port=4002, screener_client_id=2,
        watchlist_file="watchlist.json",
        volume_oi_ratio_threshold=3.0, min_volume=500, min_oi=200,
        min_premium=0.0, max_dte=45, strike_band_pct=0.10,
        max_contracts_per_ticker=30, scan_interval_min=15,
        alert_cooldown_min=60, rearm_scans=3, screener_enabled=True,
    )
    defaults.update(overrides)
    return ScreenerConfig(**defaults)


def _chain_params(expirations, strikes):
    """Fake reqSecDefOptParams result."""
    p = MagicMock()
    p.exchange = "SMART"
    p.expirations = expirations
    p.strikes = strikes
    return [p]


def test_filter_contracts_excludes_expired(monkeypatch):
    today = date(2026, 5, 26)
    # Expiry yesterday = DTE -1 → excluded
    expirations = ["20260525", "20260620"]
    strikes = [8.0]
    contracts = _build_option_contracts(
        "NVAX", _chain_params(expirations, strikes), stock_price=8.0, cfg=_cfg(), today=today
    )
    expiry_dates = [c.lastTradeDateOrContractMonth for c in contracts]
    assert "20260525" not in expiry_dates
    assert "20260620" in expiry_dates


def test_filter_contracts_excludes_beyond_max_dte(monkeypatch):
    today = date(2026, 5, 26)
    expirations = ["20260620", "20261231"]  # 25 DTE, 219 DTE
    strikes = [8.0]
    contracts = _build_option_contracts(
        "NVAX", _chain_params(expirations, strikes), stock_price=8.0,
        cfg=_cfg(max_dte=45), today=today,
    )
    expiry_dates = [c.lastTradeDateOrContractMonth for c in contracts]
    assert "20260620" in expiry_dates
    assert "20261231" not in expiry_dates


def test_filter_contracts_excludes_out_of_strike_band(monkeypatch):
    today = date(2026, 5, 26)
    expirations = ["20260620"]
    # stock_price=10.0, band=±10% → [9.0, 11.0]; strike 15 is out
    strikes = [9.0, 10.0, 11.0, 15.0]
    contracts = _build_option_contracts(
        "NVAX", _chain_params(expirations, strikes), stock_price=10.0,
        cfg=_cfg(strike_band_pct=0.10), today=today,
    )
    contract_strikes = [c.strike for c in contracts]
    assert 15.0 not in contract_strikes
    assert 10.0 in contract_strikes


def test_filter_contracts_caps_at_max_contracts_per_ticker(monkeypatch):
    today = date(2026, 5, 26)
    expirations = ["20260620"]
    strikes = [float(i) for i in range(1, 100)]  # 99 strikes
    contracts = _build_option_contracts(
        "NVAX", _chain_params(expirations, strikes), stock_price=50.0,
        cfg=_cfg(strike_band_pct=1.0, max_contracts_per_ticker=10), today=today,
    )
    assert len(contracts) <= 10
