"""
Load all settings from the .env file.
Copy .env.example → .env and fill in your values before running.
"""
import json
import os
from dotenv import load_dotenv

load_dotenv()

# ── IBKR connection ──────────────────────────────────────────────────────────
# IB Gateway (recommended for server/Pi): paper=4002, live=4001
# TWS: paper=7497, live=7496
IB_HOST      = os.getenv("IB_HOST", "127.0.0.1")
IB_PORT      = int(os.getenv("IB_PORT", "4002"))
IB_CLIENT_ID = int(os.getenv("IB_CLIENT_ID", "1"))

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
STATE_FILE   = os.getenv("STATE_FILE", "state.json")
LOG_FILE     = os.getenv("LOG_FILE", "trading.log")


def load_params() -> dict:
    """Load optimized strategy parameters from PARAMS_FILE."""
    with open(PARAMS_FILE) as f:
        return json.load(f)
