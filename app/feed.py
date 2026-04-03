"""
Market data feed.

- Intraday price bars for the target ticker: fetched from IBKR
  (reqHistoricalData, polling approach — no persistent subscription).
- VIX, SPX daily bars and fundamentals: fetched from yahooquery
  (free, no IBKR data subscription required).

The ctx dict returned has the exact same structure expected by the
vectorized indicator functions in app/indicators.py.
"""
import logging
from datetime import datetime

import numpy as np
import pandas as pd
from ib_insync import util

from . import config
from .broker import get_ib, get_contract

log = logging.getLogger(__name__)

# How many calendar days of intraday history to request on each refresh.
# Covers ~10 trading days worth of 5m bars (≥390 bars for warm-up).
_INTRADAY_DAYS = "10 D"


def _normalise(df: pd.DataFrame) -> pd.DataFrame:
    """Flatten yahooquery MultiIndex into a plain DatetimeIndex DataFrame."""
    if isinstance(df, pd.DataFrame):
        if isinstance(df.index, pd.MultiIndex):
            df = df.reset_index(level=0, drop=True)
        df.index = pd.to_datetime(df.index)
        df.sort_index(inplace=True)
    return df


def fetch_ibkr_bars(ticker: str = None, days: str = None) -> pd.DataFrame:
    """
    Fetch intraday OHLCV bars from IBKR for *ticker* at INTERVAL_MIN resolution.

    Returns a DataFrame with columns: open, high, low, close, volume
    and a timezone-aware DatetimeIndex (UTC).
    """
    ib       = get_ib()
    ticker   = ticker or config.TICKER
    days     = days or _INTRADAY_DAYS
    interval = f"{config.INTERVAL_MIN} mins"
    contract = get_contract(ticker)

    bars = ib.reqHistoricalData(
        contract,
        endDateTime="",
        durationStr=days,
        barSizeSetting=interval,
        whatToShow="TRADES",
        useRTH=True,
        formatDate=2,   # UTC timestamps
    )
    if not bars:
        log.warning(f"IBKR returned no bars for {ticker}")
        return pd.DataFrame()

    df = util.df(bars)[["date", "open", "high", "low", "close", "volume"]].copy()
    df = df.rename(columns={"date": "datetime"}).set_index("datetime")
    df.index = pd.to_datetime(df.index, utc=True)
    log.debug(f"IBKR bars: {ticker} {len(df)} bars up to {df.index[-1]}")
    return df


def fetch_context(ticker: str = None) -> dict:
    """
    Fetch all context data needed by the indicators.

    Uses yahooquery for VIX, SPX, and fundamental data — avoiding the
    need for IBKR market-data subscriptions.

    Returns a dict matching the ctx structure expected by indicators.py:
        daily_price, vix, spx_price, spx_daily, fundamentals
    """
    from yahooquery import Ticker

    ticker  = ticker or config.TICKER
    tk      = Ticker(ticker)
    bench   = Ticker("^GSPC")
    vix_tk  = Ticker("^VIX")

    period   = "60d"
    interval = f"{config.INTERVAL_MIN}m"

    daily_price = _normalise(tk.history(period=period, interval="1d"))
    vix         = _normalise(vix_tk.history(period=period, interval="1d"))
    spx_daily   = _normalise(bench.history(period=period, interval="1d"))
    spx_price   = _normalise(bench.history(period=period, interval=interval))

    ks = tk.key_stats.get(ticker.upper(), tk.key_stats.get(ticker.lower(), {}))
    fd = tk.financial_data.get(ticker.upper(), tk.financial_data.get(ticker.lower(), {}))
    sd = tk.summary_detail.get(ticker.upper(), tk.summary_detail.get(ticker.lower(), {}))

    fundamentals = {
        "trailingPE":          sd.get("trailingPE"),
        "forwardPE":           ks.get("forwardPE"),
        "debtToEquity":        fd.get("debtToEquity"),
        "totalDebt":           fd.get("totalDebt"),
        "totalCash":           fd.get("totalCash"),
        "shortRatio":          ks.get("shortRatio"),
        "sharesShort":         ks.get("sharesShort"),
        "sharesOutstanding":   ks.get("sharesOutstanding", sd.get("sharesOutstanding")),
        "shortPercentOfFloat": ks.get("shortPercentOfFloat"),
    }

    log.debug(f"Context fetched for {ticker}: "
              f"daily={len(daily_price)} bars, vix={len(vix)} bars")
    return {
        "daily_price":  daily_price,
        "vix":          vix,
        "spx_price":    spx_price,
        "spx_daily":    spx_daily,
        "fundamentals": fundamentals,
    }


def fetch_all(ticker: str = None) -> tuple:
    """
    Fetch intraday bars (IBKR) + context (yahooquery).

    Returns (price_df, ctx) ready to pass into strategy.compute().
    """
    ticker    = ticker or config.TICKER
    price_df  = fetch_ibkr_bars(ticker)
    ctx       = fetch_context(ticker)
    return price_df, ctx
