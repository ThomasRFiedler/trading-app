from datetime import datetime, timezone
import pytest
from screener.alert import format_alert
from screener.signal import ContractSnapshot


def _snap(**overrides) -> ContractSnapshot:
    defaults = dict(
        ticker="NVAX", expiry="2026-06-20", strike=8.0, right="C",
        open_interest=610, volume=4200, bid=0.45, ask=0.55,
        stock_price=7.84, stock_pct_change=0.012,
        scanned_at=datetime(2026, 5, 26, 14, 45, tzinfo=timezone.utc),
    )
    defaults.update(overrides)
    return ContractSnapshot(**defaults)


def test_format_alert_contains_ticker():
    msg = format_alert(_snap())
    assert "NVAX" in msg


def test_format_alert_contains_expiry_and_strike():
    msg = format_alert(_snap())
    assert "2026-06-20" in msg
    assert "8C" in msg


def test_format_alert_contains_vol_oi_ratio():
    snap = _snap(volume=4200, open_interest=610)
    msg = format_alert(snap)
    assert "Vol/OI" in msg
    assert "6.9" in msg  # 4200/610 ≈ 6.88


def test_format_alert_contains_premium():
    msg = format_alert(_snap())
    assert "Premium" in msg


def test_format_alert_contains_stock_price_and_pct():
    msg = format_alert(_snap(stock_price=7.84, stock_pct_change=0.012))
    assert "7.84" in msg
    assert "+1.2%" in msg


def test_format_alert_contains_seen_time():
    # scanned_at=14:45 UTC = 10:45 ET (UTC-4 in May)
    msg = format_alert(_snap())
    assert "Seen" in msg
    assert "ET" in msg


def test_format_alert_whole_strike_label():
    msg = format_alert(_snap(strike=10.0))
    assert "10C" in msg


def test_format_alert_fractional_strike_label():
    msg = format_alert(_snap(strike=7.5))
    assert "7.5C" in msg


def test_format_alert_negative_pct_change():
    msg = format_alert(_snap(stock_pct_change=-0.025))
    assert "-2.5%" in msg
