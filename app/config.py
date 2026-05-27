"""
Load all settings from the .env file.
Copy .env.example → .env and fill in your values before running.
"""
import json
import os
from dotenv import load_dotenv

load_dotenv()

# ── Mode ─────────────────────────────────────────────────────────────────────
# "stock"  → Stock contract, IBKR/yahooquery feed, US market hours enforced
# "crypto" → Crypto contract, IBKR feed (useRTH=False), 24/7 operation
TRADING_MODE = os.getenv("TRADING_MODE", "stock")

# ── IBKR connection ───────────────────────────────────────────────────────────
# IB Gateway (recommended for server/Pi): paper=4002, live=4001
# TWS: paper=7497, live=7496
IB_HOST      = os.getenv("IB_HOST", "127.0.0.1")
IB_PORT      = int(os.getenv("IB_PORT", "4002"))
IB_CLIENT_ID = int(os.getenv("IB_CLIENT_ID", "1"))

# Derived: True when connected to a paper-trading port.
_PAPER_PORTS = {4002, 7497}
IS_PAPER     = IB_PORT in _PAPER_PORTS
ACCOUNT_TYPE = "paper" if IS_PAPER else "live"

# ── Crypto settings (crypto mode only) ───────────────────────────────────────
# TICKER should be the IBKR crypto symbol, e.g. "BTC" or "ETH".
# IBKR supports: BTC, ETH, LTC, BCH, XRP (check IBKR's current crypto list).
# CRYPTO_CURRENCY is the denomination currency (typically "USD").
# CRYPTO_EXCHANGE is the IBKR custodian exchange: "PAXOS" or "ZEROHASH".
#   Check your IBKR account / contract search to confirm which one applies.
CRYPTO_CURRENCY = os.getenv("CRYPTO_CURRENCY", "USD")
CRYPTO_EXCHANGE = os.getenv("CRYPTO_EXCHANGE", "PAXOS")

# ── Strategy ─────────────────────────────────────────────────────────────────
TICKER       = os.getenv("TICKER", "AAPL")
INTERVAL_MIN = int(os.getenv("INTERVAL_MIN", "5"))       # bar size in minutes
PARAMS_FILE  = os.getenv("PARAMS_FILE", "params/latest.json")

# ── Sizing & equity ──────────────────────────────────────────────────────────
POSITION_SIZE    = float(os.getenv("POSITION_SIZE", "100.0"))    # USD per trade
STARTING_EQUITY  = float(os.getenv("STARTING_EQUITY", "10000.0"))

# ── Risk ─────────────────────────────────────────────────────────────────────
MAX_DAILY_LOSS_PCT = float(os.getenv("MAX_DAILY_LOSS_PCT", "0.02"))  # 2 %

# ── Misc ─────────────────────────────────────────────────────────────────────
STATE_FILE   = os.getenv("STATE_FILE",  "state.json")
LOG_FILE     = os.getenv("LOG_FILE",    "trading.log")
LEDGER_FILE  = os.getenv("LEDGER_FILE", "trades.jsonl")

# Set SIGNAL_LOG_DETAIL=0 to suppress the per-indicator breakdown log lines.
# Defaults to 1 (on) so you can see exactly what's firing or not firing.
SIGNAL_LOG_DETAIL = bool(int(os.getenv("SIGNAL_LOG_DETAIL", "1")))


def load_params() -> dict:
    """Load optimized strategy parameters from PARAMS_FILE."""
    with open(PARAMS_FILE) as f:
        return json.load(f)
