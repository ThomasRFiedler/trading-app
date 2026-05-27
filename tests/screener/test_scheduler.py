from datetime import datetime
from zoneinfo import ZoneInfo
import pytest
from screener.scheduler import is_market_open

ET = ZoneInfo("America/New_York")


def _et(year, month, day, hour, minute) -> datetime:
    return datetime(year, month, day, hour, minute, tzinfo=ET)


def test_market_open_during_session():
    # Tuesday 2026-05-26 10:30 ET
    assert is_market_open(_et(2026, 5, 26, 10, 30)) is True


def test_market_closed_before_open():
    assert is_market_open(_et(2026, 5, 26, 9, 0)) is False


def test_market_closed_after_close():
    assert is_market_open(_et(2026, 5, 26, 16, 0)) is False


def test_market_closed_on_weekend():
    # 2026-05-23 is a Saturday
    assert is_market_open(_et(2026, 5, 23, 11, 0)) is False


def test_market_closed_on_holiday():
    # 2026-05-25 is Memorial Day (NYSE holiday)
    assert is_market_open(_et(2026, 5, 25, 11, 0)) is False


def test_market_open_at_930():
    assert is_market_open(_et(2026, 5, 26, 9, 30)) is True


def test_market_closed_at_1600():
    assert is_market_open(_et(2026, 5, 26, 16, 0)) is False
