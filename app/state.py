"""
Persist trading position state to a JSON file so the process can
resume cleanly after a crash or restart without leaving orphan positions.
"""
import json
import logging
import os
from dataclasses import dataclass, asdict, field
from typing import Optional

from . import config

log = logging.getLogger(__name__)


@dataclass
class PositionState:
    in_position:      bool             = False
    position_type:    Optional[str]    = None   # "long" or "short"
    entry_price:      Optional[float]  = None
    entry_time:       Optional[str]    = None   # ISO format
    quantity:         Optional[float]  = None
    trade_high:       Optional[float]  = None
    trade_low:        Optional[float]  = None
    cumulative_pnl:   float            = 0.0
    total_trades:     int              = 0
    # Stamped at process startup so consumers always know the execution context.
    account_type:     str              = "unknown"  # "paper" | "live" | "unknown"
    trading_mode:     str              = ""         # "stock" | "crypto"


def load() -> PositionState:
    """Load state from the JSON file; return a fresh state if file doesn't exist."""
    path = config.STATE_FILE
    if not os.path.exists(path):
        log.info("No state file found — starting fresh.")
        return PositionState()
    with open(path) as f:
        data = json.load(f)
    log.info(f"Loaded state from {path}: in_position={data.get('in_position')}")
    return PositionState(**data)


def save(state: PositionState):
    """Write state to the JSON file (atomic via temp file)."""
    tmp = config.STATE_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(asdict(state), f, indent=2)
    os.replace(tmp, config.STATE_FILE)
