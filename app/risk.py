"""
Risk management checks.

All checks return True if trading is allowed, False if blocked.
Reasons are logged so the user can see why entries were skipped.
"""
import logging
from datetime import datetime, timezone
import pytz

from . import config

log = logging.getLogger(__name__)

_ET = pytz.timezone("America/New_York")

# Session-level P&L tracker (reset at midnight ET / process start)
_session_start_equity: float = None


def init_session(equity: float):
    """Call once at startup with the account equity to initialise the tracker."""
    global _session_start_equity
    _session_start_equity = equity
    log.info(f"Risk: session equity baseline = ${equity:,.2f}")


def is_market_open() -> bool:
    """Return True if trading is currently allowed.

    Crypto mode: IBKR crypto trades 24/7 — always returns True.
    Stock mode : Mon–Fri 9:30–16:00 ET.
    """
    if config.TRADING_MODE == "crypto":
        return True
    now = datetime.now(_ET)
    if now.weekday() >= 5:
        return False
    open_t  = now.replace(hour=9,  minute=30, second=0, microsecond=0)
    close_t = now.replace(hour=16, minute=0,  second=0, microsecond=0)
    return open_t <= now < close_t


def is_near_eod() -> bool:
    """
    Return True if we are within one bar of market close.
    Used to force-exit stock positions before EOD.

    Crypto has no end-of-day forced exit — positions can be held overnight.
    """
    if config.TRADING_MODE == "crypto":
        return False
    now    = datetime.now(_ET)
    # Last safe entry: INTERVAL_MIN minutes before 4 PM
    cutoff = now.replace(hour=15, minute=60 - config.INTERVAL_MIN,
                         second=0, microsecond=0)
    return now >= cutoff


def check_daily_loss(current_equity: float) -> bool:
    """
    Return True if today's loss is within the allowed limit.
    Returns False (block trading) if the daily loss limit is breached.
    """
    if _session_start_equity is None:
        return True  # not yet initialised
    daily_pnl = current_equity - _session_start_equity
    limit     = -abs(config.MAX_DAILY_LOSS_PCT * _session_start_equity)
    if daily_pnl < limit:
        log.warning(f"Risk: daily loss limit hit — P&L ${daily_pnl:,.2f} < "
                    f"limit ${limit:,.2f}. No new entries.")
        return False
    return True


def compute_quantity(price: float) -> float:
    """
    Return the number of shares to trade for config.POSITION_SIZE dollars.

    Returns a float (fractional shares). Round down to integer if your
    IBKR account does not support fractional shares.
    """
    if price <= 0:
        return 0.0
    return config.POSITION_SIZE / price
