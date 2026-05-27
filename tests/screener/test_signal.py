from datetime import datetime, timezone
import pytest
from screener.signal import ContractSnapshot, is_above_threshold
from screener.config import ScreenerConfig


def _cfg(**overrides) -> ScreenerConfig:
    defaults = dict(
        telegram_bot_token="", telegram_chat_id="",
        ib_host="127.0.0.1", ib_port=4002, screener_client_id=2,
        watchlist_file="watchlist.json",
        volume_oi_ratio_threshold=3.0, min_volume=500, min_oi=200,
        min_premium=10000.0, max_dte=45, strike_band_pct=0.10,
        max_contracts_per_ticker=30, scan_interval_min=15,
        alert_cooldown_min=60, rearm_scans=3, screener_enabled=True,
    )
    defaults.update(overrides)
    return ScreenerConfig(**defaults)


def _snap(**overrides) -> ContractSnapshot:
    defaults = dict(
        ticker="NVAX", expiry="2026-06-20", strike=8.0, right="C",
        open_interest=610, volume=4200,
        bid=0.45, ask=0.55,
        stock_price=7.84, stock_pct_change=0.012,
        scanned_at=datetime(2026, 5, 26, 14, 45, tzinfo=timezone.utc),
    )
    defaults.update(overrides)
    return ContractSnapshot(**defaults)


def test_mid_price():
    snap = _snap(bid=0.40, ask=0.60)
    assert snap.mid_price == pytest.approx(0.50)


def test_premium_traded():
    snap = _snap(bid=0.40, ask=0.60, volume=100)
    assert snap.premium_traded == pytest.approx(5000.0)  # 0.50 * 100 * 100


def test_vol_oi_ratio():
    snap = _snap(volume=4200, open_interest=610)
    assert snap.vol_oi_ratio == pytest.approx(4200 / 610)


def test_vol_oi_ratio_zero_oi():
    snap = _snap(volume=100, open_interest=0)
    assert snap.vol_oi_ratio == pytest.approx(100.0)  # max(0, 1) = 1


def test_contract_key():
    snap = _snap(ticker="NVAX", expiry="2026-06-20", strike=8.0)
    assert snap.contract_key == "NVAX 2026-06-20 8C"


def test_is_above_threshold_all_conditions_met():
    snap = _snap(volume=4200, open_interest=610, bid=0.45, ask=0.55)
    cfg = _cfg()  # ratio=6.88, volume=4200, oi=610, premium~47250
    assert is_above_threshold(snap, cfg) is True


def test_is_above_threshold_fails_volume():
    snap = _snap(volume=100, open_interest=610, bid=0.45, ask=0.55)
    assert is_above_threshold(snap, _cfg()) is False


def test_is_above_threshold_fails_oi():
    snap = _snap(volume=4200, open_interest=10, bid=0.45, ask=0.55)
    assert is_above_threshold(snap, _cfg()) is False


def test_is_above_threshold_fails_ratio():
    snap = _snap(volume=600, open_interest=610, bid=0.45, ask=0.55)
    # ratio = 600/610 ≈ 0.98 < 3.0
    assert is_above_threshold(snap, _cfg()) is False


def test_is_above_threshold_fails_premium():
    snap = _snap(volume=600, open_interest=200, bid=0.05, ask=0.07)
    # ratio=3.0 ok, volume=600 ok, oi=200 ok, premium=0.06*600*100=3600 < 10000
    assert is_above_threshold(snap, _cfg()) is False


def test_is_above_threshold_premium_disabled():
    snap = _snap(volume=600, open_interest=200, bid=0.05, ask=0.07)
    cfg = _cfg(min_premium=0)  # disable premium check
    assert is_above_threshold(snap, cfg) is True


def test_contract_key_whole_strike():
    snap = _snap(strike=10.0)
    assert snap.contract_key == "NVAX 2026-06-20 10C"


def test_contract_key_fractional_strike():
    snap = _snap(strike=7.5)
    assert snap.contract_key == "NVAX 2026-06-20 7.5C"
