"""
Market data feed.

Stock mode:
  - Intraday price bars: IBKR reqHistoricalData (useRTH=True)
  - VIX, SPX, daily bars, fundamentals: yahooquery

Crypto mode:
  - Intraday price bars: IBKR reqHistoricalData (useRTH=False, Crypto contract)
  - Daily bars for OBV: IBKR reqHistoricalData (1 day bars)
  - VIX, SPX: yahooquery (useful macro context; weights can be zeroed in params)
  - Fundamentals: empty (P/E, D/E, short interest don't exist for crypto)

The ctx dict returned has the same structure expected by indicators.py in both modes.
"""
import logging
from datetime import datetime

import numpy as np
import pandas as pd
from ib_insync import util

from . import config
from .broker import get_ib, get_contract

log = logging.getLogger(__name__)

# Calendar days of intraday history to request on each bar refresh.
# Stocks: ~10 trading days at 5m ≈ 780 bars.
# Crypto (useRTH=False): 10 days * ~24h * 12 bars/h ≈ 2 880 bars — ample warm-up.
_INTRADAY_DAYS = "10 D"
_DAILY_DAYS    = "60 D"    # for OBV daily bars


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
    Fetch intraday OHLCV bars from IBKR at INTERVAL_MIN resolution.

    useRTH=False for crypto (24/5 market); useRTH=True for stocks.
    Returns a UTC-aware DatetimeIndex DataFrame.
    """
    ib       = get_ib()
    ticker   = ticker or config.TICKER
    days     = days or _INTRADAY_DAYS
    interval = f"{config.INTERVAL_MIN} mins"
    contract = get_contract(ticker)
    use_rth  = config.TRADING_MODE != "crypto"

    # IBKR crypto requires AGGTRADES; stocks use TRADES
    what_to_show = "AGGTRADES" if config.TRADING_MODE == "crypto" else "TRADES"

    bars = ib.reqHistoricalData(
        contract,
        endDateTime="",
        durationStr=days,
        barSizeSetting=interval,
        whatToShow=what_to_show,
        useRTH=use_rth,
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


def _fetch_ibkr_daily_bars(ticker: str) -> pd.DataFrame:
    """
    Fetch daily OHLCV bars from IBKR (used by the OBV indicator in crypto mode).

    Returns a tz-naive DatetimeIndex DataFrame to match the format expected
    by _daily_to_intraday_pos() in indicators.py.
    """
    ib       = get_ib()
    contract = get_contract(ticker)

    bars = ib.reqHistoricalData(
        contract,
        endDateTime="",
        durationStr=_DAILY_DAYS,
        barSizeSetting="1 day",
        whatToShow="AGGTRADES",
        useRTH=False,
        formatDate=2,
    )
    if not bars:
        log.warning(f"IBKR returned no daily bars for {ticker}")
        return pd.DataFrame()

    df = util.df(bars)[["date", "open", "high", "low", "close", "volume"]].copy()
    df = df.rename(columns={"date": "datetime"}).set_index("datetime")
    # tz-naive to match yahooquery daily format expected by indicators.py
    df.index = pd.to_datetime(df.index, utc=True).tz_localize(None)
    log.debug(f"IBKR daily bars: {ticker} {len(df)} bars")
    return df


def fetch_context(ticker: str = None) -> dict:
    """
    Fetch context data needed by the indicators.

    VIX and SPX always come from yahooquery (no IBKR subscription needed).
    Daily price (for OBV): yahooquery in stock mode, IBKR in crypto mode.
    Fundamentals: yahooquery in stock mode, empty dict in crypto mode.
    """
    from yahooquery import Ticker

    ticker = ticker or config.TICKER
    period = "60d"
    interval = f"{config.INTERVAL_MIN}m"

    bench  = Ticker("^GSPC")
    vix_tk = Ticker("^VIX")

    vix       = _normalise(vix_tk.history(period=period, interval="1d"))
    spx_daily = _normalise(bench.history(period=period, interval="1d"))
    spx_price = _normalise(bench.history(period=period, interval=interval))

    if config.TRADING_MODE == "crypto":
        daily_price  = _fetch_ibkr_daily_bars(ticker)
        fundamentals = {}
    else:
        tk          = Ticker(ticker)
        daily_price = _normalise(tk.history(period=period, interval="1d"))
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
    Fetch intraday bars (IBKR) + context.

    Returns (price_df, ctx) ready to pass into strategy.compute().
    """
    ticker   = ticker or config.TICKER
    price_df = fetch_ibkr_bars(ticker)
    ctx      = fetch_context(ticker)
    return price_df, ctx
