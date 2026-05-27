"""
Trade ledger — append-only record of every closed trade.

Format: JSON Lines (.jsonl) — one self-contained JSON object per line.
File  : configured via LEDGER_FILE in config (default: trades.jsonl).

Using JSON Lines rather than a JSON array means:
  - Appends are a single write (no read-modify-write cycle).
  - The file is never left in a partially-written state on crash.
  - Each line can be parsed independently with any tool.

Fields per record
-----------------
closed_at      : ISO-8601 UTC timestamp of trade close
account_type   : "paper" | "live"   (derived from IB_PORT at startup)
trading_mode   : "stock" | "crypto"
ticker         : e.g. "BTC", "AAPL"
direction      : "long" | "short"
entry_price    : float
exit_price     : float (actual fill)
entry_time     : bar timestamp of entry (ISO string)
exit_time      : bar timestamp of exit  (ISO string)
quantity       : shares / coins traded
position_size  : USD notional used to size the trade
gross_pnl      : USD P/L before commission
commission     : USD commission (entry leg + exit leg)
net_pnl        : USD P/L after commission
cumulative_pnl : running net P/L total for this session
exit_reason    : "take_profit" | "stop_loss" | "eod_exit" | "manual"
"""
import json
import logging
import os
from datetime import datetime, timezone

from . import config

log = logging.getLogger(__name__)


def append_trade(
    direction: str,
    entry_price: float,
    exit_price: float,
    entry_time: str,
    exit_time: str,
    quantity: float,
    gross_pnl: float,
    commission: float,
    net_pnl: float,
    cumulative_pnl: float,
    exit_reason: str,
) -> None:
    """
    Append one closed-trade record to the ledger.

    Never raises — errors are logged so a ledger write failure cannot
    interrupt the live trading loop.
    """
    record = {
        "closed_at":      datetime.now(timezone.utc).isoformat(),
        "account_type":   config.ACCOUNT_TYPE,
        "trading_mode":   config.TRADING_MODE,
        "ticker":         config.TICKER,
        "direction":      direction,
        "entry_price":    round(float(entry_price), 8),
        "exit_price":     round(float(exit_price),  8),
        "entry_time":     str(entry_time),
        "exit_time":      str(exit_time),
        "quantity":       round(float(quantity), 8),
        "position_size":  config.POSITION_SIZE,
        "gross_pnl":      round(float(gross_pnl),      4),
        "commission":     round(float(commission),      4),
        "net_pnl":        round(float(net_pnl),         4),
        "cumulative_pnl": round(float(cumulative_pnl),  4),
        "exit_reason":    exit_reason,
    }
    try:
        ledger_path = config.LEDGER_FILE
        parent = os.path.dirname(ledger_path)
        if parent:
            os.makedirs(parent, exist_ok=True)
        with open(ledger_path, "a") as f:
            f.write(json.dumps(record) + "\n")
    except Exception as exc:
        log.error(f"[ledger] Failed to write trade record: {exc}")


def read_all() -> list[dict]:
    """
    Read the full ledger and return a list of trade dicts (oldest first).

    Safe to call even if the file does not exist yet.
    """
    path = config.LEDGER_FILE
    if not os.path.exists(path):
        return []
    records = []
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if line:
                    records.append(json.loads(line))
    except Exception as exc:
        log.error(f"[ledger] Failed to read ledger: {exc}")
    return records
