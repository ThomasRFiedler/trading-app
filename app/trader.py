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

Hot-reload: send SIGHUP to reload params from PARAMS_FILE without
restarting the process. Used by run.sh --workflow after deploying
new optimized parameters.
"""
import logging
import signal as _signal
import time
from datetime import datetime, timezone
import pytz

import numpy as np

from . import config, broker, feed, ledger, risk, state, strategy

log = logging.getLogger(__name__)

_ET           = pytz.timezone("America/New_York")
_EOD_BUFFER_S = 3   # seconds after bar boundary before requesting data

# Mutable params container — updated in-place by the SIGHUP handler
# so the bar loop always reads the current values without a restart.
_params: dict = {}


def _setup_sighup_reload():
    """Register a SIGHUP handler that hot-reloads strategy params from disk."""
    def _handler(signum, frame):
        try:
            new = config.load_params()
            _params.update(new)
            log.info(
                f"[SIGHUP] Params reloaded — "
                f"n={_params['n']:.4f}  "
                f"SL={_params['stop_loss']:.2%}  "
                f"TP={_params['take_profit']:.2%}"
            )
        except Exception as exc:
            log.error(f"[SIGHUP] Failed to reload params: {exc}")

    _signal.signal(_signal.SIGHUP, _handler)


def _sleep_until_next_bar():
    """Sleep until the next INTERVAL_MIN boundary + EOD_BUFFER_S seconds."""
    now      = datetime.now(timezone.utc).astimezone(_ET)
    minutes  = now.minute
    secs     = now.second
    interval = config.INTERVAL_MIN
    mins_into = minutes % interval
    secs_remaining = (interval - mins_into) * 60 - secs + _EOD_BUFFER_S
    if secs_remaining <= _EOD_BUFFER_S:
        secs_remaining += interval * 60
    log.info(f"Sleeping {secs_remaining:.0f}s until next {interval}m bar...")
    time.sleep(secs_remaining)


def _exit_position(pos: state.PositionState, exit_price: float,
                   exit_reason: str, bar_time) -> state.PositionState:
    """Submit a market exit order, log the trade, write to ledger, update state."""
    action = "SELL" if pos.position_type == "long" else "BUY"
    result = broker.place_market_order(action, pos.quantity)
    fill   = result["fill_price"] or exit_price

    # Commission on both the entry and exit legs
    entry_commission = broker.compute_commission(pos.entry_price * pos.quantity)
    exit_commission  = broker.compute_commission(fill * pos.quantity)
    commission       = entry_commission + exit_commission

    if pos.position_type == "long":
        gross_pnl = (fill - pos.entry_price) / pos.entry_price * config.POSITION_SIZE
    else:
        gross_pnl = (pos.entry_price - fill) / pos.entry_price * config.POSITION_SIZE

    net_pnl = gross_pnl - commission

    pos.cumulative_pnl += net_pnl
    pos.total_trades   += 1

    log.info(
        f"EXIT [{exit_reason}] {pos.position_type} {config.TICKER} "
        f"entry={pos.entry_price:.4f} exit={fill:.4f} "
        f"commission=${commission:.2f} net_pnl=${net_pnl:.2f} cum_pnl=${pos.cumulative_pnl:.2f}"
    )

    ledger.append_trade(
        direction      = pos.position_type,
        entry_price    = pos.entry_price,
        exit_price     = fill,
        entry_time     = pos.entry_time,
        exit_time      = bar_time,
        quantity       = pos.quantity,
        gross_pnl      = gross_pnl,
        commission     = commission,
        net_pnl        = net_pnl,
        cumulative_pnl = pos.cumulative_pnl,
        exit_reason    = exit_reason,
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
    log.info(f"  Trading App starting — {config.TICKER} @ {config.INTERVAL_MIN}m bars "
             f"[mode={config.TRADING_MODE}]")
    log.info("=" * 60)

    # ── SIGHUP hot-reload ────────────────────────────────────────────
    _setup_sighup_reload()

    # ── Connect ──────────────────────────────────────────────────────
    broker.connect()

    # ── Load params (into mutable _params so SIGHUP can update it) ──
    _params.update(config.load_params())
    log.info(f"Params: n={_params['n']:.4f} SL={_params['stop_loss']:.2%} "
             f"TP={_params['take_profit']:.2%}")

    # ── Equity / risk init ───────────────────────────────────────────
    equity = broker.get_equity()
    risk.init_session(equity)
    log.info(f"Account equity: ${equity:,.2f}")

    # ── Load persisted state (crash recovery) ────────────────────────
    pos = state.load()
    # Stamp account_type and trading_mode every startup so state.json always
    # reflects the current execution context (paper vs live, stock vs crypto).
    pos.account_type = config.ACCOUNT_TYPE
    pos.trading_mode = config.TRADING_MODE
    state.save(pos)
    log.info(
        f"Account type : {config.ACCOUNT_TYPE.upper()}  "
        f"(port {config.IB_PORT})  |  mode={config.TRADING_MODE}"
    )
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

            # Read params each bar — SIGHUP may have updated them
            weights     = _params["weights"]
            stop_loss   = _params["stop_loss"]
            take_profit = _params["take_profit"]
            n           = _params["n"]

            # ── Compute signal ────────────────────────────────────────
            signal_sum, breakdown = strategy.compute_with_breakdown(
                price_df, ctx, weights
            )

            # Summary line — always logged
            gap        = n - abs(signal_sum)
            direction  = "LONG" if signal_sum >= n else ("SHORT" if signal_sum <= -n else "flat")
            gap_str    = f"need {gap:+.3f}" if direction == "flat" else "ENTRY"
            log.info(
                f"Bar {bar_time}  {config.TICKER}  close={bar_close:.4f}  "
                f"sum={signal_sum:+.4f}  n=±{n:.4f}  → {direction} ({gap_str})"
            )

            # Per-indicator breakdown — toggle with SIGNAL_LOG_DETAIL=0
            if config.SIGNAL_LOG_DETAIL and breakdown:
                lines = ["  [INDICATORS]"]
                for b in breakdown:
                    sig_str    = f"{b['raw']:+d}" if b["raw"] != 0 else " 0"
                    contrib_str = f"{b['contribution']:+.4f}"
                    zeroed_tag  = "  [w=0, disabled]" if b["zeroed"] else ""
                    lines.append(
                        f"    {b['name']:<20}  w={b['weight']:.4f}  "
                        f"sig={sig_str}  contrib={contrib_str}{zeroed_tag}"
                    )
                log.info("\n".join(lines))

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
                    pos = _exit_position(pos, exit_price, exit_reason, bar_time)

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
