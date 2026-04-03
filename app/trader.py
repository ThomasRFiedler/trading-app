"""
Main trading loop.

On every bar close:
  1. Fetch latest price bars (IBKR) and context (yahooquery).
  2. Compute weighted signal sum.
  3. If in a position: check TP / SL / EOD exit.
  4. If flat: check entry signal.
  5. Persist state.

The loop sleeps until the next bar boundary + a 3-second buffer to
ensure the bar has closed on the IBKR side before we request data.
"""
import logging
import time
from datetime import datetime, timezone
import pytz

import numpy as np

from . import config, broker, feed, risk, state, strategy

log = logging.getLogger(__name__)

_ET       = pytz.timezone("America/New_York")
_EOD_BUFFER_S = 3   # seconds after bar boundary before requesting data


def _sleep_until_next_bar():
    """Sleep until the next INTERVAL_MIN boundary + EOD_BUFFER_S seconds."""
    now     = datetime.now(timezone.utc).astimezone(_ET)
    minutes = now.minute
    secs    = now.second
    interval = config.INTERVAL_MIN
    mins_into = minutes % interval
    secs_remaining = (interval - mins_into) * 60 - secs + _EOD_BUFFER_S
    if secs_remaining <= _EOD_BUFFER_S:
        secs_remaining += interval * 60
    log.info(f"Sleeping {secs_remaining:.0f}s until next {interval}m bar...")
    time.sleep(secs_remaining)


def _exit_position(pos: state.PositionState, exit_price: float,
                   exit_reason: str) -> state.PositionState:
    """Submit a market exit order, log the trade, update and return state."""
    action = "SELL" if pos.position_type == "long" else "BUY"
    result = broker.place_market_order(action, pos.quantity)
    fill   = result["fill_price"] or exit_price

    if pos.position_type == "long":
        net_pnl = (fill - pos.entry_price) / pos.entry_price * config.POSITION_SIZE
    else:
        net_pnl = (pos.entry_price - fill) / pos.entry_price * config.POSITION_SIZE

    pos.cumulative_pnl += net_pnl
    pos.total_trades   += 1

    log.info(
        f"EXIT [{exit_reason}] {pos.position_type} {config.TICKER} "
        f"entry={pos.entry_price:.4f} exit={fill:.4f} "
        f"net_pnl=${net_pnl:.2f} cum_pnl=${pos.cumulative_pnl:.2f}"
    )

    pos.in_position   = False
    pos.position_type = None
    pos.entry_price   = None
    pos.entry_time    = None
    pos.quantity      = None
    pos.trade_high    = None
    pos.trade_low     = None
    return pos


def run():
    """
    Connect to IBKR, load params/state, and run the trading loop.
    Call this from run.py.
    """
    log.info("=" * 60)
    log.info(f"  Trading App starting — {config.TICKER} @ {config.INTERVAL_MIN}m bars")
    log.info("=" * 60)

    # ── Connect ──────────────────────────────────────────────────────
    broker.connect()

    # ── Load params ──────────────────────────────────────────────────
    params      = config.load_params()
    weights     = params["weights"]
    stop_loss   = params["stop_loss"]
    take_profit = params["take_profit"]
    n           = params["n"]
    log.info(f"Params: n={n:.4f} SL={stop_loss:.2%} TP={take_profit:.2%}")

    # ── Equity / risk init ───────────────────────────────────────────
    equity = broker.get_equity()
    risk.init_session(equity)
    log.info(f"Account equity: ${equity:,.2f}")

    # ── Load persisted state (crash recovery) ────────────────────────
    pos = state.load()
    if pos.in_position:
        log.warning(f"Resuming with open {pos.position_type} position "
                    f"entered at {pos.entry_price:.4f} on {pos.entry_time}")

    # ── Main loop ────────────────────────────────────────────────────
    while True:
        try:
            # ── Wait for next bar ─────────────────────────────────────
            if not risk.is_market_open():
                log.info("Market closed — waiting 60s...")
                time.sleep(60)
                continue

            _sleep_until_next_bar()

            # ── Fetch data ────────────────────────────────────────────
            price_df, ctx = feed.fetch_all(config.TICKER)
            if price_df.empty:
                log.warning("No price data returned, skipping bar.")
                continue

            last_bar   = price_df.iloc[-1]
            bar_close  = float(last_bar["close"])
            bar_high   = float(last_bar["high"])
            bar_low    = float(last_bar["low"])
            bar_time   = price_df.index[-1]
            is_eod     = risk.is_near_eod()

            # ── Compute signal ────────────────────────────────────────
            signal_sum = strategy.compute(price_df, ctx, weights)
            log.info(f"Bar {bar_time} close={bar_close:.4f} signal_sum={signal_sum:.4f}")

            # ── Exit logic ────────────────────────────────────────────
            if pos.in_position:
                pos.trade_high = max(pos.trade_high or bar_high, bar_high)
                pos.trade_low  = min(pos.trade_low  or bar_low,  bar_low)

                exit_price  = None
                exit_reason = None

                if pos.position_type == "long":
                    pct = (bar_close - pos.entry_price) / pos.entry_price
                    if pct >= take_profit:
                        exit_price, exit_reason = bar_close, "take_profit"
                    elif pct <= -stop_loss:
                        exit_price, exit_reason = bar_close, "stop_loss"
                else:  # short
                    pct = (pos.entry_price - bar_close) / pos.entry_price
                    if pct >= take_profit:
                        exit_price, exit_reason = bar_close, "take_profit"
                    elif pct <= -stop_loss:
                        exit_price, exit_reason = bar_close, "stop_loss"

                if exit_price is None and is_eod:
                    exit_price, exit_reason = bar_close, "eod_exit"

                if exit_price is not None:
                    pos = _exit_position(pos, exit_price, exit_reason)

            # ── Entry logic ───────────────────────────────────────────
            if not pos.in_position and not is_eod:
                equity = broker.get_equity()
                if risk.check_daily_loss(equity):
                    qty = risk.compute_quantity(bar_close)
                    if qty > 0:
                        if signal_sum >= n:
                            result = broker.place_market_order("BUY", qty)
                            pos.in_position   = True
                            pos.position_type = "long"
                            pos.entry_price   = result["fill_price"] or bar_close
                            pos.entry_time    = str(bar_time)
                            pos.quantity      = qty
                            pos.trade_high    = bar_high
                            pos.trade_low     = bar_low
                            log.info(f"ENTER long {config.TICKER} "
                                     f"qty={qty:.4f} @ {pos.entry_price:.4f} "
                                     f"signal={signal_sum:.4f}")

                        elif signal_sum <= -n:
                            result = broker.place_market_order("SELL", qty)
                            pos.in_position   = True
                            pos.position_type = "short"
                            pos.entry_price   = result["fill_price"] or bar_close
                            pos.entry_time    = str(bar_time)
                            pos.quantity      = qty
                            pos.trade_high    = bar_high
                            pos.trade_low     = bar_low
                            log.info(f"ENTER short {config.TICKER} "
                                     f"qty={qty:.4f} @ {pos.entry_price:.4f} "
                                     f"signal={signal_sum:.4f}")

            # ── Persist state ─────────────────────────────────────────
            state.save(pos)

        except KeyboardInterrupt:
            log.info("Keyboard interrupt — shutting down.")
            break
        except Exception as e:
            log.exception(f"Unhandled error in trading loop: {e}")
            log.info("Sleeping 30s before retry...")
            time.sleep(30)

    broker.disconnect()
    log.info("Trading app stopped.")
