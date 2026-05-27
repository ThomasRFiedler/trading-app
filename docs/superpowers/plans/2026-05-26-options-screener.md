# Options Flow Screener Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a `screener/` module to trading-app that scans a watchlist of small-cap tickers every 15 minutes during NYSE hours, detects unusual call options volume/OI flow, and delivers Telegram alerts with interactive bot commands.

**Architecture:** Two threads in one process — APScheduler owns the IBKR session and fires scans; `python-telegram-bot` runs its own asyncio event loop on a daemon thread. They communicate via a thread-safe `send_alert` callback. SQLite persists raw snapshots and alert state for deduplication and bot replies.

**Tech Stack:** `ib_insync`, `apscheduler>=3.10`, `python-telegram-bot>=20.0`, `exchange_calendars>=4.5`, `sqlite3` (stdlib)

---

## File Map

| File | Action | Responsibility |
|---|---|---|
| `screener/__init__.py` | Create | Package marker |
| `screener/config.py` | Create | Load all screener env vars into `ScreenerConfig` dataclass |
| `screener/signal.py` | Create | `ContractSnapshot` dataclass + `is_above_threshold()` pure function |
| `screener/state.py` | Create | SQLite persistence: record snapshots, evaluate alert re-arm logic, query active signals, track scan results |
| `screener/universe.py` | Create | Load `watchlist.json` into a list of ticker strings |
| `screener/ibkr_client.py` | Create | IB session singleton with reconnect logic (clientId=2) |
| `screener/options.py` | Create | Fetch stock price + option chain + contract snapshots from IBKR |
| `screener/alert.py` | Create | `format_alert()` + `ScreenerBot` (Telegram send + command handlers) |
| `screener/scheduler.py` | Create | `is_market_open()`, scan lock, `run_scan()`, `ScreenerScheduler` |
| `run_screener.py` | Create | Entrypoint: wire config → state → bot → scheduler, start both threads |
| `watchlist.json` | Create | Seed watchlist |
| `requirements.txt` | Modify | Add `apscheduler`, `python-telegram-bot`, `exchange_calendars` |
| `.env.example` | Modify | Add screener env var block |
| `tests/screener/` | Create | Unit tests for signal, state, universe, options filter logic, scheduler market-hours |

---

## Task 1: Scaffolding, Config, Dependencies

**Files:**
- Create: `screener/__init__.py`
- Create: `screener/config.py`
- Create: `watchlist.json`
- Modify: `requirements.txt`
- Modify: `.env.example`
- Create: `tests/__init__.py`
- Create: `tests/screener/__init__.py`
- Create: `tests/screener/test_config.py`

- [ ] **Step 1: Write failing config smoke test**

```python
# tests/screener/test_config.py
import os
import pytest
from screener.config import load_config, ScreenerConfig


def test_load_config_returns_dataclass_with_defaults(monkeypatch):
    monkeypatch.delenv("TELEGRAM_BOT_TOKEN", raising=False)
    monkeypatch.delenv("TELEGRAM_CHAT_ID", raising=False)
    cfg = load_config()
    assert isinstance(cfg, ScreenerConfig)
    assert cfg.screener_client_id == 2
    assert cfg.volume_oi_ratio_threshold == 3.0
    assert cfg.min_volume == 500
    assert cfg.min_oi == 200
    assert cfg.min_premium == 10000.0
    assert cfg.max_dte == 45
    assert cfg.strike_band_pct == 0.10
    assert cfg.max_contracts_per_ticker == 30
    assert cfg.scan_interval_min == 15
    assert cfg.alert_cooldown_min == 60
    assert cfg.rearm_scans == 3
    assert cfg.screener_enabled is True


def test_screener_enabled_false_when_env_set(monkeypatch):
    monkeypatch.setenv("SCREENER_ENABLED", "false")
    cfg = load_config()
    assert cfg.screener_enabled is False
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd /mnt/c/Users/tommy/Documents/Workspace/Git/trading-app
python -m pytest tests/screener/test_config.py -v
```

Expected: `ModuleNotFoundError: No module named 'screener'`

- [ ] **Step 3: Create package skeleton**

```python
# screener/__init__.py
# (empty)
```

```python
# tests/__init__.py
# (empty)
```

```python
# tests/screener/__init__.py
# (empty)
```

- [ ] **Step 4: Implement `screener/config.py`**

```python
# screener/config.py
import os
from dataclasses import dataclass
from dotenv import load_dotenv

load_dotenv()


@dataclass
class ScreenerConfig:
    telegram_bot_token: str
    telegram_chat_id: str
    ib_host: str
    ib_port: int
    screener_client_id: int
    watchlist_file: str
    volume_oi_ratio_threshold: float
    min_volume: int
    min_oi: int
    min_premium: float
    max_dte: int
    strike_band_pct: float
    max_contracts_per_ticker: int
    scan_interval_min: int
    alert_cooldown_min: int
    rearm_scans: int
    screener_enabled: bool


def load_config() -> ScreenerConfig:
    return ScreenerConfig(
        telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", ""),
        telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", ""),
        ib_host=os.getenv("IB_HOST", "127.0.0.1"),
        ib_port=int(os.getenv("IB_PORT", "4002")),
        screener_client_id=int(os.getenv("SCREENER_CLIENT_ID", "2")),
        watchlist_file=os.getenv("WATCHLIST_FILE", "watchlist.json"),
        volume_oi_ratio_threshold=float(os.getenv("VOLUME_OI_RATIO_THRESHOLD", "3.0")),
        min_volume=int(os.getenv("MIN_VOLUME", "500")),
        min_oi=int(os.getenv("MIN_OI", "200")),
        min_premium=float(os.getenv("MIN_PREMIUM", "10000")),
        max_dte=int(os.getenv("MAX_DTE", "45")),
        strike_band_pct=float(os.getenv("STRIKE_BAND_PCT", "0.10")),
        max_contracts_per_ticker=int(os.getenv("MAX_CONTRACTS_PER_TICKER", "30")),
        scan_interval_min=int(os.getenv("SCAN_INTERVAL_MIN", "15")),
        alert_cooldown_min=int(os.getenv("ALERT_COOLDOWN_MIN", "60")),
        rearm_scans=int(os.getenv("REARM_SCANS", "3")),
        screener_enabled=os.getenv("SCREENER_ENABLED", "true").lower() == "true",
    )
```

- [ ] **Step 5: Run test to verify it passes**

```bash
python -m pytest tests/screener/test_config.py -v
```

Expected: 2 PASSED

- [ ] **Step 6: Create `watchlist.json`**

```json
["NVAX", "ACMR", "SNDL", "OCGN", "CLOV"]
```

- [ ] **Step 7: Add dependencies to `requirements.txt`**

Append to `requirements.txt`:

```
# Screener
apscheduler>=3.10.0
python-telegram-bot>=20.0
exchange_calendars>=4.5.0
```

- [ ] **Step 8: Add screener block to `.env.example`**

Append to `.env.example`:

```
# -----------------------------------------------------------------
# Options Flow Screener (run_screener.py)
# -----------------------------------------------------------------
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=

# Screener uses clientId=2 so it coexists with the trader (clientId=1)
SCREENER_CLIENT_ID=2

WATCHLIST_FILE=watchlist.json

# Signal thresholds
VOLUME_OI_RATIO_THRESHOLD=3.0
MIN_VOLUME=500
MIN_OI=200
MIN_PREMIUM=10000

# Scan behaviour
MAX_DTE=45
STRIKE_BAND_PCT=0.10
MAX_CONTRACTS_PER_TICKER=30
SCAN_INTERVAL_MIN=15

# Alert re-arm: re-alerts only after REARM_SCANS consecutive below-threshold
# scans AND ALERT_COOLDOWN_MIN minutes have elapsed since last spike
ALERT_COOLDOWN_MIN=60
REARM_SCANS=3

# Set false to silence alerts without stopping the process
SCREENER_ENABLED=true
```

- [ ] **Step 9: Install new dependencies**

```bash
pip install apscheduler "python-telegram-bot>=20.0" exchange_calendars
```

Expected: no errors

- [ ] **Step 10: Commit**

```bash
git add screener/__init__.py screener/config.py tests/__init__.py tests/screener/__init__.py tests/screener/test_config.py watchlist.json requirements.txt .env.example
git commit -m "feat(screener): scaffolding, config, dependencies"
```

---

## Task 2: Signal Dataclass and Scoring

**Files:**
- Create: `screener/signal.py`
- Create: `tests/screener/test_signal.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/screener/test_signal.py
from datetime import datetime, timezone
import pytest
from screener.signal import ContractSnapshot, is_above_threshold
from screener.config import ScreenerConfig


def _cfg(**overrides) -> ScreenerConfig:
    defaults = dict(
        telegram_bot_token="", telegram_chat_id="",
        ib_host="127.0.0.1", ib_port=4002, screener_client_id=2,
        watchlist_file="watchlist.json",
        volume_oi_ratio_threshold=3.0, min_volume=500, min_oi=200,
        min_premium=10000.0, max_dte=45, strike_band_pct=0.10,
        max_contracts_per_ticker=30, scan_interval_min=15,
        alert_cooldown_min=60, rearm_scans=3, screener_enabled=True,
    )
    defaults.update(overrides)
    return ScreenerConfig(**defaults)


def _snap(**overrides) -> ContractSnapshot:
    defaults = dict(
        ticker="NVAX", expiry="2026-06-20", strike=8.0, right="C",
        open_interest=610, volume=4200,
        bid=0.45, ask=0.55,
        stock_price=7.84, stock_pct_change=0.012,
        scanned_at=datetime(2026, 5, 26, 14, 45, tzinfo=timezone.utc),
    )
    defaults.update(overrides)
    return ContractSnapshot(**defaults)


def test_mid_price():
    snap = _snap(bid=0.40, ask=0.60)
    assert snap.mid_price == pytest.approx(0.50)


def test_premium_traded():
    snap = _snap(bid=0.40, ask=0.60, volume=100)
    assert snap.premium_traded == pytest.approx(5000.0)  # 0.50 * 100 * 100


def test_vol_oi_ratio():
    snap = _snap(volume=4200, open_interest=610)
    assert snap.vol_oi_ratio == pytest.approx(4200 / 610)


def test_vol_oi_ratio_zero_oi():
    snap = _snap(volume=100, open_interest=0)
    assert snap.vol_oi_ratio == pytest.approx(100.0)  # max(0, 1) = 1


def test_contract_key():
    snap = _snap(ticker="NVAX", expiry="2026-06-20", strike=8.0)
    assert snap.contract_key == "NVAX 2026-06-20 8C"


def test_is_above_threshold_all_conditions_met():
    snap = _snap(volume=4200, open_interest=610, bid=0.45, ask=0.55)
    cfg = _cfg()  # ratio=6.88, volume=4200, oi=610, premium~47250
    assert is_above_threshold(snap, cfg) is True


def test_is_above_threshold_fails_volume():
    snap = _snap(volume=100, open_interest=610, bid=0.45, ask=0.55)
    assert is_above_threshold(snap, _cfg()) is False


def test_is_above_threshold_fails_oi():
    snap = _snap(volume=4200, open_interest=10, bid=0.45, ask=0.55)
    assert is_above_threshold(snap, _cfg()) is False


def test_is_above_threshold_fails_ratio():
    snap = _snap(volume=600, open_interest=610, bid=0.45, ask=0.55)
    # ratio = 600/610 ≈ 0.98 < 3.0
    assert is_above_threshold(snap, _cfg()) is False


def test_is_above_threshold_fails_premium():
    snap = _snap(volume=600, open_interest=200, bid=0.05, ask=0.07)
    # ratio=3.0 ok, volume=600 ok, oi=200 ok, premium=0.06*600*100=3600 < 10000
    assert is_above_threshold(snap, _cfg()) is False


def test_is_above_threshold_premium_disabled():
    snap = _snap(volume=600, open_interest=200, bid=0.05, ask=0.07)
    cfg = _cfg(min_premium=0)  # disable premium check
    assert is_above_threshold(snap, cfg) is True


def test_contract_key_whole_strike():
    snap = _snap(strike=10.0)
    assert snap.contract_key == "NVAX 2026-06-20 10C"


def test_contract_key_fractional_strike():
    snap = _snap(strike=7.5)
    assert snap.contract_key == "NVAX 2026-06-20 7.5C"
```

- [ ] **Step 2: Run test to verify it fails**

```bash
python -m pytest tests/screener/test_signal.py -v
```

Expected: `ModuleNotFoundError: No module named 'screener.signal'`

- [ ] **Step 3: Implement `screener/signal.py`**

```python
# screener/signal.py
from dataclasses import dataclass
from datetime import datetime


@dataclass
class ContractSnapshot:
    ticker: str
    expiry: str           # "YYYY-MM-DD"
    strike: float
    right: str            # "C"
    open_interest: int
    volume: int
    bid: float
    ask: float
    stock_price: float
    stock_pct_change: float
    scanned_at: datetime  # UTC

    @property
    def mid_price(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def premium_traded(self) -> float:
        return self.mid_price * self.volume * 100

    @property
    def vol_oi_ratio(self) -> float:
        return self.volume / max(self.open_interest, 1)

    @property
    def contract_key(self) -> str:
        strike_str = f"{self.strike:g}"
        return f"{self.ticker} {self.expiry} {strike_str}C"


def is_above_threshold(snap: "ContractSnapshot", cfg) -> bool:
    """
    Returns True when all four signal conditions are met.
    cfg is a ScreenerConfig; typed as Any to avoid circular import.
    """
    if snap.vol_oi_ratio < cfg.volume_oi_ratio_threshold:
        return False
    if snap.volume < cfg.min_volume:
        return False
    if snap.open_interest < cfg.min_oi:
        return False
    if cfg.min_premium > 0 and snap.premium_traded < cfg.min_premium:
        return False
    return True
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
python -m pytest tests/screener/test_signal.py -v
```

Expected: 11 PASSED

- [ ] **Step 5: Commit**

```bash
git add screener/signal.py tests/screener/test_signal.py
git commit -m "feat(screener): ContractSnapshot dataclass and is_above_threshold signal"
```

---

## Task 3: State / SQLite

**Files:**
- Create: `screener/state.py`
- Create: `tests/screener/test_state.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/screener/test_state.py
from datetime import datetime, timezone, timedelta
import pytest
from screener.state import ScreenerState
from screener.signal import ContractSnapshot
from screener.config import ScreenerConfig


def _cfg(**overrides) -> ScreenerConfig:
    defaults = dict(
        telegram_bot_token="", telegram_chat_id="",
        ib_host="127.0.0.1", ib_port=4002, screener_client_id=2,
        watchlist_file="watchlist.json",
        volume_oi_ratio_threshold=3.0, min_volume=500, min_oi=200,
        min_premium=0.0, max_dte=45, strike_band_pct=0.10,
        max_contracts_per_ticker=30, scan_interval_min=15,
        alert_cooldown_min=60, rearm_scans=3, screener_enabled=True,
    )
    defaults.update(overrides)
    return ScreenerConfig(**defaults)


def _snap(scanned_at=None, **overrides) -> ContractSnapshot:
    defaults = dict(
        ticker="NVAX", expiry="2026-06-20", strike=8.0, right="C",
        open_interest=610, volume=4200, bid=0.45, ask=0.55,
        stock_price=7.84, stock_pct_change=0.012,
        scanned_at=scanned_at or datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc),
    )
    defaults.update(overrides)
    return ContractSnapshot(**defaults)


@pytest.fixture
def state(tmp_path):
    return ScreenerState(str(tmp_path / "test.db"))


def test_schema_created(state):
    conn = state._conn()
    tables = {r[0] for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'"
    ).fetchall()}
    assert {"snapshots", "alert_state", "scan_results"} == tables


def test_record_snapshot_persists_row(state):
    snap = _snap()
    state.record_snapshot(snap)
    conn = state._conn()
    row = conn.execute("SELECT ticker, strike, volume FROM snapshots").fetchone()
    assert row == ("NVAX", 8.0, 4200)


def test_record_snapshot_stores_stock_price_and_pct_change(state):
    snap = _snap(stock_price=7.84, stock_pct_change=0.012)
    state.record_snapshot(snap)
    row = state._conn().execute(
        "SELECT stock_price, stock_pct_change FROM snapshots"
    ).fetchone()
    assert row[0] == pytest.approx(7.84)
    assert row[1] == pytest.approx(0.012)


# ── Alert state: first observation above threshold ────────────────────────────

def test_first_above_threshold_fires_alert(state):
    snap = _snap()
    result = state.evaluate_alert_state(snap, above=True, cfg=_cfg())
    assert result is True


def test_first_above_threshold_inserts_suppressed_row(state):
    snap = _snap()
    state.evaluate_alert_state(snap, above=True, cfg=_cfg())
    row = state._conn().execute(
        "SELECT armed FROM alert_state WHERE ticker='NVAX'"
    ).fetchone()
    assert row[0] == 0  # suppressed after alert


# ── Alert state: stays above threshold ───────────────────────────────────────

def test_second_above_threshold_does_not_fire(state):
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 5, 26, 14, 15, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=_cfg())
    result = state.evaluate_alert_state(_snap(scanned_at=t1), above=True, cfg=_cfg())
    assert result is False


def test_above_threshold_updates_last_above_threshold_at(state):
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 5, 26, 14, 15, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=_cfg())
    state.evaluate_alert_state(_snap(scanned_at=t1), above=True, cfg=_cfg())
    row = state._conn().execute(
        "SELECT last_above_threshold_at FROM alert_state WHERE ticker='NVAX'"
    ).fetchone()
    assert t1.isoformat() in row[0]


# ── Alert state: below threshold, re-arm logic ───────────────────────────────

def test_below_threshold_increments_consecutive_below(state):
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 5, 26, 14, 15, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=_cfg())
    state.evaluate_alert_state(_snap(scanned_at=t1), above=False, cfg=_cfg())
    row = state._conn().execute(
        "SELECT consecutive_below_scans FROM alert_state WHERE ticker='NVAX'"
    ).fetchone()
    assert row[0] == 1


def test_does_not_rearm_until_both_conditions_met(state):
    cfg = _cfg(rearm_scans=3, alert_cooldown_min=60)
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=cfg)
    # 3 consecutive below scans but only 30 min elapsed — cooldown not met
    for i in range(1, 4):
        t = t0 + timedelta(minutes=i * 10)
        state.evaluate_alert_state(_snap(scanned_at=t), above=False, cfg=cfg)
    row = state._conn().execute(
        "SELECT armed FROM alert_state WHERE ticker='NVAX'"
    ).fetchone()
    assert row[0] == 0  # still suppressed


def test_rearms_when_both_conditions_met(state):
    cfg = _cfg(rearm_scans=3, alert_cooldown_min=60)
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=cfg)
    # 3 consecutive below scans AND 75 min elapsed
    for i in range(1, 4):
        t = t0 + timedelta(minutes=i * 25)
        state.evaluate_alert_state(_snap(scanned_at=t), above=False, cfg=cfg)
    row = state._conn().execute(
        "SELECT armed FROM alert_state WHERE ticker='NVAX'"
    ).fetchone()
    assert row[0] == 1  # re-armed


def test_noisy_print_resets_consecutive_below_and_cooldown(state):
    cfg = _cfg(rearm_scans=3, alert_cooldown_min=60)
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=cfg)
    # 2 scans below
    state.evaluate_alert_state(_snap(scanned_at=t0 + timedelta(minutes=15)), above=False, cfg=cfg)
    state.evaluate_alert_state(_snap(scanned_at=t0 + timedelta(minutes=30)), above=False, cfg=cfg)
    # Goes above again — resets consecutive_below and advances last_above_threshold_at
    t_spike = t0 + timedelta(minutes=45)
    state.evaluate_alert_state(_snap(scanned_at=t_spike), above=True, cfg=cfg)
    row = state._conn().execute(
        "SELECT consecutive_below_scans, last_above_threshold_at FROM alert_state WHERE ticker='NVAX'"
    ).fetchone()
    assert row[0] == 0
    assert t_spike.isoformat() in row[1]


def test_rearmed_contract_fires_again_on_next_above(state):
    cfg = _cfg(rearm_scans=3, alert_cooldown_min=60)
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=cfg)
    for i in range(1, 4):
        t = t0 + timedelta(minutes=i * 25)
        state.evaluate_alert_state(_snap(scanned_at=t), above=False, cfg=cfg)
    # Now re-armed; next above should fire
    t_refire = t0 + timedelta(minutes=120)
    result = state.evaluate_alert_state(_snap(scanned_at=t_refire), above=True, cfg=cfg)
    assert result is True


# ── Scan results ──────────────────────────────────────────────────────────────

def test_record_scan_result_success(state):
    state.record_scan_result(success=True, tickers=5, alerts=2)
    status = state.get_status()
    assert status["last_success"]["tickers"] == 5
    assert status["last_success"]["alerts"] == 2


def test_record_scan_result_error(state):
    state.record_scan_result(success=False, tickers=0, alerts=0, error="timeout")
    status = state.get_status()
    assert "timeout" in status["last_error"]["message"]


def test_alerts_today_counts_todays_alerts(state):
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=_cfg())
    status = state.get_status()
    assert status["alerts_today"] >= 1


# ── Active signals ────────────────────────────────────────────────────────────

def test_get_active_signals_empty_before_scan(state):
    assert state.get_active_signals("NVAX") == []


def test_get_active_signals_returns_contract_above_threshold(state):
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    snap = _snap(scanned_at=t0)
    state.record_snapshot(snap)
    state.evaluate_alert_state(snap, above=True, cfg=_cfg())
    state.record_scan_result(success=True, tickers=1, alerts=1)
    signals = state.get_active_signals("NVAX")
    assert len(signals) == 1
    assert signals[0]["ticker"] == "NVAX"
    assert signals[0]["strike"] == 8.0


def test_get_active_signals_excludes_below_threshold_contract(state):
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 5, 26, 14, 15, tzinfo=timezone.utc)
    snap0 = _snap(scanned_at=t0)
    snap1 = _snap(scanned_at=t1)
    state.record_snapshot(snap0)
    state.evaluate_alert_state(snap0, above=True, cfg=_cfg())
    state.record_snapshot(snap1)
    state.evaluate_alert_state(snap1, above=False, cfg=_cfg())
    state.record_scan_result(success=True, tickers=1, alerts=0)
    signals = state.get_active_signals("NVAX")
    assert signals == []


def test_get_active_signals_no_signal_for_unknown_ticker(state):
    assert state.get_active_signals("AAPL") == []
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
python -m pytest tests/screener/test_state.py -v
```

Expected: `ModuleNotFoundError: No module named 'screener.state'`

- [ ] **Step 3: Implement `screener/state.py`**

```python
# screener/state.py
import sqlite3
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from screener.signal import ContractSnapshot

ET = ZoneInfo("America/New_York")


class ScreenerState:
    def __init__(self, db_path: str):
        self._db_path = db_path
        self._init_schema()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        conn = self._conn()
        conn.executescript("""
            CREATE TABLE IF NOT EXISTS snapshots (
                id INTEGER PRIMARY KEY,
                ticker TEXT NOT NULL,
                expiry TEXT NOT NULL,
                strike REAL NOT NULL,
                right TEXT NOT NULL,
                open_interest INTEGER,
                volume INTEGER,
                mid_price REAL,
                premium_traded REAL,
                stock_price REAL,
                stock_pct_change REAL,
                scanned_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS alert_state (
                ticker TEXT NOT NULL,
                expiry TEXT NOT NULL,
                strike REAL NOT NULL,
                right TEXT NOT NULL,
                first_alerted_at TEXT,
                last_alerted_at TEXT,
                last_above_threshold_at TEXT,
                consecutive_below_scans INTEGER DEFAULT 0,
                armed INTEGER DEFAULT 1,
                PRIMARY KEY (ticker, expiry, strike, right)
            );
            CREATE TABLE IF NOT EXISTS scan_results (
                id INTEGER PRIMARY KEY,
                scanned_at TEXT NOT NULL,
                success INTEGER NOT NULL,
                tickers_scanned INTEGER DEFAULT 0,
                alerts_fired INTEGER DEFAULT 0,
                error_message TEXT
            );
        """)
        conn.commit()

    def record_snapshot(self, snap: ContractSnapshot) -> None:
        conn = self._conn()
        conn.execute(
            """INSERT INTO snapshots
               (ticker, expiry, strike, right, open_interest, volume, mid_price,
                premium_traded, stock_price, stock_pct_change, scanned_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (snap.ticker, snap.expiry, snap.strike, snap.right,
             snap.open_interest, snap.volume, snap.mid_price,
             snap.premium_traded, snap.stock_price, snap.stock_pct_change,
             snap.scanned_at.isoformat()),
        )
        conn.commit()

    def evaluate_alert_state(self, snap: ContractSnapshot, above: bool, cfg) -> bool:
        """
        Returns True if an alert should fire.
        Updates alert_state accordingly.
        """
        key = (snap.ticker, snap.expiry, snap.strike, snap.right)
        now_iso = snap.scanned_at.isoformat()
        conn = self._conn()

        row = conn.execute(
            """SELECT armed, first_alerted_at, last_alerted_at,
                      last_above_threshold_at, consecutive_below_scans
               FROM alert_state WHERE ticker=? AND expiry=? AND strike=? AND right=?""",
            key,
        ).fetchone()

        if above:
            if row is None:
                # First observation: fire alert, insert as suppressed
                conn.execute(
                    """INSERT INTO alert_state
                       (ticker, expiry, strike, right, first_alerted_at, last_alerted_at,
                        last_above_threshold_at, consecutive_below_scans, armed)
                       VALUES (?,?,?,?,?,?,?,?,?)""",
                    (*key, now_iso, now_iso, now_iso, 0, 0),
                )
                conn.commit()
                return True

            armed = bool(row["armed"])
            # Always advance the threshold timestamp and reset consecutive_below
            conn.execute(
                """UPDATE alert_state
                   SET last_above_threshold_at=?, consecutive_below_scans=0
                   WHERE ticker=? AND expiry=? AND strike=? AND right=?""",
                (now_iso, *key),
            )
            if armed:
                conn.execute(
                    """UPDATE alert_state SET armed=0, last_alerted_at=?
                       WHERE ticker=? AND expiry=? AND strike=? AND right=?""",
                    (now_iso, *key),
                )
                conn.commit()
                return True
            conn.commit()
            return False

        else:  # below threshold
            if row is None:
                return False
            if bool(row["armed"]):
                return False  # already armed, nothing to update

            new_below = row["consecutive_below_scans"] + 1
            last_above = datetime.fromisoformat(row["last_above_threshold_at"])
            if last_above.tzinfo is None:
                last_above = last_above.replace(tzinfo=timezone.utc)
            elapsed_min = (snap.scanned_at - last_above).total_seconds() / 60

            cooldown_ok = elapsed_min >= cfg.alert_cooldown_min
            scans_ok = new_below >= cfg.rearm_scans
            new_armed = 1 if (cooldown_ok and scans_ok) else 0

            conn.execute(
                """UPDATE alert_state SET consecutive_below_scans=?, armed=?
                   WHERE ticker=? AND expiry=? AND strike=? AND right=?""",
                (new_below, new_armed, *key),
            )
            conn.commit()
            return False

    def record_scan_result(
        self, success: bool, tickers: int, alerts: int, error: str = None
    ) -> None:
        conn = self._conn()
        conn.execute(
            """INSERT INTO scan_results
               (scanned_at, success, tickers_scanned, alerts_fired, error_message)
               VALUES (?,?,?,?,?)""",
            (datetime.now(timezone.utc).isoformat(), int(success), tickers, alerts, error),
        )
        conn.commit()

    def get_status(self) -> dict:
        conn = self._conn()
        last_ok = conn.execute(
            """SELECT scanned_at, tickers_scanned, alerts_fired FROM scan_results
               WHERE success=1 ORDER BY scanned_at DESC LIMIT 1"""
        ).fetchone()
        last_err = conn.execute(
            """SELECT scanned_at, error_message FROM scan_results
               WHERE success=0 ORDER BY scanned_at DESC LIMIT 1"""
        ).fetchone()
        today_start = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        alerts_today = conn.execute(
            "SELECT COUNT(*) FROM alert_state WHERE last_alerted_at >= ?",
            (today_start.isoformat(),),
        ).fetchone()[0]

        result: dict = {"alerts_today": alerts_today}
        if last_ok:
            dt = datetime.fromisoformat(last_ok["scanned_at"]).astimezone(ET)
            result["last_success"] = {
                "time": dt.strftime("%H:%M ET"),
                "tickers": last_ok["tickers_scanned"],
                "alerts": last_ok["alerts_fired"],
            }
        if last_err:
            dt = datetime.fromisoformat(last_err["scanned_at"]).astimezone(ET)
            result["last_error"] = {
                "time": dt.strftime("%H:%M ET"),
                "message": last_err["error_message"] or "",
            }
        return result

    def get_active_signals(self, ticker: str) -> list[dict]:
        """
        Returns contracts for ticker where the latest snapshot coincides with
        last_above_threshold_at (i.e., signal is still live as of the last scan).
        """
        conn = self._conn()
        last_scan = conn.execute(
            "SELECT scanned_at FROM scan_results WHERE success=1 ORDER BY scanned_at DESC LIMIT 1"
        ).fetchone()
        if not last_scan:
            return []

        rows = conn.execute(
            """SELECT s.ticker, s.expiry, s.strike, s.right,
                      s.open_interest, s.volume, s.mid_price, s.premium_traded,
                      s.stock_price, s.stock_pct_change, s.scanned_at,
                      a.last_above_threshold_at
               FROM snapshots s
               INNER JOIN (
                   SELECT ticker, expiry, strike, right, MAX(scanned_at) AS latest
                   FROM snapshots WHERE ticker = ?
                   GROUP BY ticker, expiry, strike, right
               ) latest_s ON s.ticker=latest_s.ticker AND s.expiry=latest_s.expiry
                          AND s.strike=latest_s.strike AND s.right=latest_s.right
                          AND s.scanned_at=latest_s.latest
               LEFT JOIN alert_state a ON s.ticker=a.ticker AND s.expiry=a.expiry
                                      AND s.strike=a.strike AND s.right=a.right
               WHERE s.ticker = ?""",
            (ticker, ticker),
        ).fetchall()

        result = []
        for row in rows:
            snap_at = row["scanned_at"]
            above_at = row["last_above_threshold_at"]
            if not above_at or above_at < snap_at:
                continue
            vol_oi_ratio = row["volume"] / max(row["open_interest"], 1)
            result.append({
                "ticker": row["ticker"],
                "expiry": row["expiry"],
                "strike": row["strike"],
                "right": row["right"],
                "open_interest": row["open_interest"],
                "volume": row["volume"],
                "mid_price": row["mid_price"],
                "premium_traded": row["premium_traded"],
                "stock_price": row["stock_price"],
                "stock_pct_change": row["stock_pct_change"],
                "scanned_at": snap_at,
                "vol_oi_ratio": vol_oi_ratio,
            })
        return result
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
python -m pytest tests/screener/test_state.py -v
```

Expected: all PASSED

- [ ] **Step 5: Commit**

```bash
git add screener/state.py tests/screener/test_state.py
git commit -m "feat(screener): SQLite state — snapshots, alert re-arm, scan results"
```

---

## Task 4: Universe (Watchlist Loader)

**Files:**
- Create: `screener/universe.py`
- Create: `tests/screener/test_universe.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/screener/test_universe.py
import json
import pytest
from screener.universe import load_watchlist


def test_load_watchlist_returns_list(tmp_path):
    f = tmp_path / "wl.json"
    f.write_text(json.dumps(["NVAX", "ACMR", "SNDL"]))
    result = load_watchlist(str(f))
    assert result == ["NVAX", "ACMR", "SNDL"]


def test_load_watchlist_uppercases_tickers(tmp_path):
    f = tmp_path / "wl.json"
    f.write_text(json.dumps(["nvax", "acmr"]))
    result = load_watchlist(str(f))
    assert result == ["NVAX", "ACMR"]


def test_load_watchlist_deduplicates(tmp_path):
    f = tmp_path / "wl.json"
    f.write_text(json.dumps(["NVAX", "NVAX", "ACMR"]))
    result = load_watchlist(str(f))
    assert result.count("NVAX") == 1


def test_load_watchlist_raises_on_missing_file():
    with pytest.raises(FileNotFoundError):
        load_watchlist("/nonexistent/path.json")
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
python -m pytest tests/screener/test_universe.py -v
```

Expected: `ModuleNotFoundError: No module named 'screener.universe'`

- [ ] **Step 3: Implement `screener/universe.py`**

```python
# screener/universe.py
import json


def load_watchlist(path: str) -> list[str]:
    with open(path) as f:
        tickers = json.load(f)
    seen = set()
    result = []
    for t in tickers:
        u = t.upper()
        if u not in seen:
            seen.add(u)
            result.append(u)
    return result
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
python -m pytest tests/screener/test_universe.py -v
```

Expected: 4 PASSED

- [ ] **Step 5: Commit**

```bash
git add screener/universe.py tests/screener/test_universe.py
git commit -m "feat(screener): watchlist loader"
```

---

## Task 5: IBKR Client

**Files:**
- Create: `screener/ibkr_client.py`

No unit test (requires live IBKR connection). Verified during integration in Task 9.

- [ ] **Step 1: Implement `screener/ibkr_client.py`**

```python
# screener/ibkr_client.py
import logging
from ib_insync import IB

log = logging.getLogger(__name__)
_ib: IB = None


def get_ib(host: str = "127.0.0.1", port: int = 4002, client_id: int = 2) -> IB:
    global _ib
    if _ib is None or not _ib.isConnected():
        _ib = IB()
        _ib.connect(host, port, clientId=client_id)
        log.info(f"Screener connected to IBKR {host}:{port} clientId={client_id}")
    return _ib


def disconnect() -> None:
    global _ib
    if _ib and _ib.isConnected():
        _ib.disconnect()
        log.info("Screener disconnected from IBKR")
```

- [ ] **Step 2: Commit**

```bash
git add screener/ibkr_client.py
git commit -m "feat(screener): IBKR client singleton"
```

---

## Task 6: Options Data Fetching

**Files:**
- Create: `screener/options.py`
- Create: `tests/screener/test_options.py`

- [ ] **Step 1: Write failing tests**

The tests mock `ib_insync` objects and verify that filtering (DTE, strike band, cap) works correctly.

```python
# tests/screener/test_options.py
from datetime import date, datetime, timezone
from unittest.mock import MagicMock, patch
import pytest
from screener.config import ScreenerConfig
from screener.options import _filter_contracts, _build_option_contracts


def _cfg(**overrides) -> ScreenerConfig:
    defaults = dict(
        telegram_bot_token="", telegram_chat_id="",
        ib_host="127.0.0.1", ib_port=4002, screener_client_id=2,
        watchlist_file="watchlist.json",
        volume_oi_ratio_threshold=3.0, min_volume=500, min_oi=200,
        min_premium=0.0, max_dte=45, strike_band_pct=0.10,
        max_contracts_per_ticker=30, scan_interval_min=15,
        alert_cooldown_min=60, rearm_scans=3, screener_enabled=True,
    )
    defaults.update(overrides)
    return ScreenerConfig(**defaults)


def _chain_params(expirations, strikes):
    """Fake reqSecDefOptParams result."""
    p = MagicMock()
    p.exchange = "SMART"
    p.expirations = expirations
    p.strikes = strikes
    return [p]


def test_filter_contracts_excludes_expired(monkeypatch):
    today = date(2026, 5, 26)
    # Expiry yesterday = DTE -1 → excluded
    expirations = ["20260525", "20260620"]
    strikes = [8.0]
    contracts = _build_option_contracts(
        "NVAX", _chain_params(expirations, strikes), stock_price=8.0, cfg=_cfg(), today=today
    )
    expiry_dates = [c.lastTradeDateOrContractMonth for c in contracts]
    assert "20260525" not in expiry_dates
    assert "20260620" in expiry_dates


def test_filter_contracts_excludes_beyond_max_dte(monkeypatch):
    today = date(2026, 5, 26)
    expirations = ["20260620", "20261231"]  # 25 DTE, 219 DTE
    strikes = [8.0]
    contracts = _build_option_contracts(
        "NVAX", _chain_params(expirations, strikes), stock_price=8.0,
        cfg=_cfg(max_dte=45), today=today,
    )
    expiry_dates = [c.lastTradeDateOrContractMonth for c in contracts]
    assert "20260620" in expiry_dates
    assert "20261231" not in expiry_dates


def test_filter_contracts_excludes_out_of_strike_band(monkeypatch):
    today = date(2026, 5, 26)
    expirations = ["20260620"]
    # stock_price=10.0, band=±10% → [9.0, 11.0]; strike 15 is out
    strikes = [9.0, 10.0, 11.0, 15.0]
    contracts = _build_option_contracts(
        "NVAX", _chain_params(expirations, strikes), stock_price=10.0,
        cfg=_cfg(strike_band_pct=0.10), today=today,
    )
    contract_strikes = [c.strike for c in contracts]
    assert 15.0 not in contract_strikes
    assert 10.0 in contract_strikes


def test_filter_contracts_caps_at_max_contracts_per_ticker(monkeypatch):
    today = date(2026, 5, 26)
    expirations = ["20260620"]
    strikes = [float(i) for i in range(1, 100)]  # 99 strikes
    contracts = _build_option_contracts(
        "NVAX", _chain_params(expirations, strikes), stock_price=50.0,
        cfg=_cfg(strike_band_pct=1.0, max_contracts_per_ticker=10), today=today,
    )
    assert len(contracts) <= 10
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
python -m pytest tests/screener/test_options.py -v
```

Expected: `ModuleNotFoundError: No module named 'screener.options'`

- [ ] **Step 3: Implement `screener/options.py`**

```python
# screener/options.py
import logging
from datetime import date, datetime, timezone
from ib_insync import IB, Stock, Option
from screener.signal import ContractSnapshot
from screener.config import ScreenerConfig

log = logging.getLogger(__name__)


def _build_option_contracts(
    ticker: str,
    chain_params: list,
    stock_price: float,
    cfg: ScreenerConfig,
    today: date = None,
) -> list:
    today = today or date.today()
    contracts = []
    for params in chain_params:
        if params.exchange != "SMART":
            continue
        for expiry_str in params.expirations:
            expiry_date = datetime.strptime(expiry_str, "%Y%m%d").date()
            dte = (expiry_date - today).days
            if dte < 0 or dte > cfg.max_dte:
                continue
            for strike in params.strikes:
                if abs(strike - stock_price) / stock_price > cfg.strike_band_pct:
                    continue
                contracts.append(Option(ticker, expiry_str, strike, "C", "SMART"))

    contracts.sort(
        key=lambda c: (
            (datetime.strptime(c.lastTradeDateOrContractMonth, "%Y%m%d").date() - today).days,
            abs(c.strike - stock_price),
        )
    )
    return contracts[: cfg.max_contracts_per_ticker]


def _filter_contracts(contracts: list, stock_price: float, cfg: ScreenerConfig) -> list:
    today = date.today()
    out = []
    for c in contracts:
        expiry_date = datetime.strptime(c.lastTradeDateOrContractMonth, "%Y%m%d").date()
        dte = (expiry_date - today).days
        if dte < 0 or dte > cfg.max_dte:
            continue
        if abs(c.strike - stock_price) / stock_price > cfg.strike_band_pct:
            continue
        out.append(c)
    return out


def _fetch_stock_price(ib: IB, ticker: str) -> tuple[float, float]:
    """Returns (current_price, pct_change_vs_prior_close)."""
    contract = Stock(ticker, "SMART", "USD")
    ib.qualifyContracts(contract)
    td = ib.reqMktData(contract, "", snapshot=True)
    ib.sleep(1)
    price = float(td.last or td.close or 0.0)
    prior_close = float(td.close or 0.0)
    pct_change = (price - prior_close) / prior_close if prior_close else 0.0
    ib.cancelMktData(contract)
    return price, pct_change


def fetch_ticker_snapshots(
    ib: IB, ticker: str, cfg: ScreenerConfig
) -> list[ContractSnapshot]:
    """Fetch all qualifying call option snapshots for one ticker."""
    try:
        stock_price, stock_pct_change = _fetch_stock_price(ib, ticker)
    except Exception as e:
        log.warning(f"{ticker}: stock price fetch failed: {e}")
        return []

    if not stock_price:
        log.warning(f"{ticker}: stock price is 0, skipping")
        return []

    stock_contract = Stock(ticker, "SMART", "USD")
    ib.qualifyContracts(stock_contract)
    chain_params = ib.reqSecDefOptParams(
        ticker, "", "STK", stock_contract.conId
    )
    if not chain_params:
        log.warning(f"{ticker}: no option chain params returned")
        return []

    contracts = _build_option_contracts(
        ticker, chain_params, stock_price, cfg
    )
    if not contracts:
        return []

    try:
        qualified = ib.qualifyContracts(*contracts)
    except Exception as e:
        log.warning(f"{ticker}: contract qualify failed: {e}")
        raise

    tickers_data = []
    for c in qualified:
        td = ib.reqMktData(c, "101", snapshot=True)
        tickers_data.append((c, td))

    ib.sleep(2)

    snapshots = []
    now = datetime.now(timezone.utc)
    for contract, td in tickers_data:
        bid = float(td.bid or 0.0)
        ask = float(td.ask or 0.0)
        if bid <= 0 and ask <= 0:
            ib.cancelMktData(contract)
            continue
        expiry_str = datetime.strptime(
            contract.lastTradeDateOrContractMonth, "%Y%m%d"
        ).date().isoformat()
        snapshots.append(
            ContractSnapshot(
                ticker=ticker,
                expiry=expiry_str,
                strike=contract.strike,
                right="C",
                open_interest=int(td.openInterest or 0),
                volume=int(td.volume or 0),
                bid=bid,
                ask=ask,
                stock_price=stock_price,
                stock_pct_change=stock_pct_change,
                scanned_at=now,
            )
        )
        ib.cancelMktData(contract)

    return snapshots
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
python -m pytest tests/screener/test_options.py -v
```

Expected: 4 PASSED

- [ ] **Step 5: Commit**

```bash
git add screener/options.py tests/screener/test_options.py
git commit -m "feat(screener): options chain fetch and contract filtering"
```

---

## Task 7: Alert Formatting and Telegram Bot

**Files:**
- Create: `screener/alert.py`
- Create: `tests/screener/test_alert.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/screener/test_alert.py
from datetime import datetime, timezone
import pytest
from screener.alert import format_alert
from screener.signal import ContractSnapshot


def _snap(**overrides) -> ContractSnapshot:
    defaults = dict(
        ticker="NVAX", expiry="2026-06-20", strike=8.0, right="C",
        open_interest=610, volume=4200, bid=0.45, ask=0.55,
        stock_price=7.84, stock_pct_change=0.012,
        scanned_at=datetime(2026, 5, 26, 14, 45, tzinfo=timezone.utc),
    )
    defaults.update(overrides)
    return ContractSnapshot(**defaults)


def test_format_alert_contains_ticker():
    msg = format_alert(_snap())
    assert "NVAX" in msg


def test_format_alert_contains_expiry_and_strike():
    msg = format_alert(_snap())
    assert "2026-06-20" in msg
    assert "8C" in msg


def test_format_alert_contains_vol_oi_ratio():
    snap = _snap(volume=4200, open_interest=610)
    msg = format_alert(snap)
    assert "Vol/OI" in msg
    assert "6.9" in msg  # 4200/610 ≈ 6.88


def test_format_alert_contains_premium():
    msg = format_alert(_snap())
    assert "Premium" in msg


def test_format_alert_contains_stock_price_and_pct():
    msg = format_alert(_snap(stock_price=7.84, stock_pct_change=0.012))
    assert "7.84" in msg
    assert "+1.2%" in msg


def test_format_alert_contains_seen_time():
    # scanned_at=14:45 UTC = 10:45 ET (UTC-4 in May)
    msg = format_alert(_snap())
    assert "Seen" in msg
    assert "ET" in msg


def test_format_alert_whole_strike_label():
    msg = format_alert(_snap(strike=10.0))
    assert "10C" in msg


def test_format_alert_fractional_strike_label():
    msg = format_alert(_snap(strike=7.5))
    assert "7.5C" in msg


def test_format_alert_negative_pct_change():
    msg = format_alert(_snap(stock_pct_change=-0.025))
    assert "-2.5%" in msg
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
python -m pytest tests/screener/test_alert.py -v
```

Expected: `ModuleNotFoundError: No module named 'screener.alert'`

- [ ] **Step 3: Implement `screener/alert.py`**

```python
# screener/alert.py
import asyncio
import logging
import threading
from datetime import date
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from screener.signal import ContractSnapshot

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")


def format_alert(snap: ContractSnapshot) -> str:
    expiry_date = date.fromisoformat(snap.expiry)
    dte = (expiry_date - date.today()).days
    strike_str = f"{snap.strike:g}"
    seen = snap.scanned_at.astimezone(ET).strftime("%H:%M ET")
    pct_str = f"{snap.stock_pct_change:+.1%}"
    ratio = snap.vol_oi_ratio
    return (
        f"🚨 {snap.ticker} — unusual call flow\n"
        f"{snap.expiry} {strike_str}C | {dte} DTE\n"
        f"Vol {snap.volume:,} | OI {snap.open_interest:,} | Vol/OI {ratio:.1f}×\n"
        f"Premium ~${snap.premium_traded:,.0f} | Stock ${snap.stock_price:.2f} ({pct_str})\n"
        f"Seen {seen}"
    )


class ScreenerBot:
    def __init__(self, cfg, state, scheduler):
        self._cfg = cfg
        self._state = state
        self._scheduler = scheduler
        self._app = None
        self._loop: asyncio.AbstractEventLoop = None
        self._thread: threading.Thread = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="telegram-bot")
        self._thread.start()

    def send(self, message: str) -> None:
        if self._loop and not self._loop.is_closed():
            asyncio.run_coroutine_threadsafe(self._send_async(message), self._loop)

    async def _send_async(self, message: str) -> None:
        try:
            await self._app.bot.send_message(chat_id=self._cfg.telegram_chat_id, text=message)
        except Exception as e:
            log.warning(f"Telegram send failed: {e}; retrying once")
            try:
                await self._app.bot.send_message(chat_id=self._cfg.telegram_chat_id, text=message)
            except Exception as e2:
                log.error(f"Telegram retry failed: {e2}")

    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._start_polling())
        except Exception as e:
            log.error(f"Telegram bot crashed: {e}")

    async def _start_polling(self) -> None:
        self._app = Application.builder().token(self._cfg.telegram_bot_token).build()
        self._app.add_handler(
            MessageHandler(filters.TEXT & filters.Regex(r"(?i)^why\s+\S+"), self._handle_why)
        )
        self._app.add_handler(CommandHandler("scan", self._handle_scan))
        self._app.add_handler(CommandHandler("status", self._handle_status))
        self._app.add_handler(CommandHandler("watchlist", self._handle_watchlist))
        async with self._app:
            await self._app.start()
            await self._app.updater.start_polling()
            await asyncio.Event().wait()  # run until cancelled

    async def _handle_why(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        parts = update.message.text.strip().split()
        ticker = parts[1].upper() if len(parts) > 1 else ""
        signals = self._state.get_active_signals(ticker)
        if not signals:
            await update.message.reply_text(f"No active signal for {ticker}.")
            return
        lines = []
        for s in signals:
            dte = (date.fromisoformat(s["expiry"]) - date.today()).days
            vol_oi = s["vol_oi_ratio"]
            lines.append(
                f"{s['ticker']} {s['expiry']} {s['strike']:g}C | {dte} DTE\n"
                f"Vol {s['volume']:,} | OI {s['open_interest']:,} | Vol/OI {vol_oi:.1f}×\n"
                f"Premium ~${s['premium_traded']:,.0f} | Stock ${s['stock_price']:.2f}\n"
                f"Seen {s['scanned_at']}"
            )
        await update.message.reply_text("\n\n".join(lines))

    async def _handle_scan(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        triggered = self._scheduler.trigger_now()
        if triggered:
            await update.message.reply_text("Scan triggered.")
        else:
            await update.message.reply_text("Scan in progress — try again shortly.")

    async def _handle_status(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        from screener.ibkr_client import get_ib
        ib = get_ib(self._cfg.ib_host, self._cfg.ib_port, self._cfg.screener_client_id)
        ibkr_str = (
            f"connected (clientId={self._cfg.screener_client_id})"
            if ib.isConnected()
            else "disconnected"
        )
        status = self._state.get_status()
        lines = [
            f"Screener: {'ENABLED' if self._cfg.screener_enabled else 'DISABLED'}",
            f"IBKR: {ibkr_str}",
        ]
        if "last_success" in status:
            s = status["last_success"]
            lines.append(f"Last scan: {s['time']} ✓ ({s['tickers']} tickers, {s['alerts']} alerts)")
        if "last_error" in status:
            e = status["last_error"]
            lines.append(f"Last error: {e['time']} — {e['message']}")
        lines.append(f"Alerts today: {status['alerts_today']}")
        await update.message.reply_text("\n".join(lines))

    async def _handle_watchlist(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        from screener.universe import load_watchlist
        tickers = load_watchlist(self._cfg.watchlist_file)
        await update.message.reply_text(
            f"Watchlist ({len(tickers)} tickers):\n" + ", ".join(tickers)
        )
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
python -m pytest tests/screener/test_alert.py -v
```

Expected: 9 PASSED

- [ ] **Step 5: Commit**

```bash
git add screener/alert.py tests/screener/test_alert.py
git commit -m "feat(screener): format_alert and ScreenerBot Telegram handler"
```

---

## Task 8: Scheduler and Market Hours

**Files:**
- Create: `screener/scheduler.py`
- Create: `tests/screener/test_scheduler.py`

- [ ] **Step 1: Write failing tests**

```python
# tests/screener/test_scheduler.py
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
```

- [ ] **Step 2: Run tests to verify they fail**

```bash
python -m pytest tests/screener/test_scheduler.py -v
```

Expected: `ModuleNotFoundError: No module named 'screener.scheduler'`

- [ ] **Step 3: Implement `screener/scheduler.py`**

```python
# screener/scheduler.py
import logging
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
from apscheduler.schedulers.background import BackgroundScheduler

from screener.config import ScreenerConfig
from screener.state import ScreenerState

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
_NYSE = xcals.get_calendar("XNYS")
_scan_lock = threading.Lock()


def is_market_open(dt: datetime = None) -> bool:
    dt = dt or datetime.now(ET)
    try:
        if not _NYSE.is_session(dt.date()):
            return False
    except Exception:
        return False
    open_time = dt.replace(hour=9, minute=30, second=0, microsecond=0)
    close_time = dt.replace(hour=16, minute=0, second=0, microsecond=0)
    return open_time <= dt < close_time


def run_scan(cfg: ScreenerConfig, state: ScreenerState, send_alert_fn) -> None:
    from screener.ibkr_client import get_ib
    from screener.universe import load_watchlist
    from screener.options import fetch_ticker_snapshots
    from screener.signal import is_above_threshold
    from screener.alert import format_alert

    if not cfg.screener_enabled:
        log.info("Screener disabled, skipping scan")
        return
    if not is_market_open():
        log.debug("Market closed, skipping scan")
        return
    if not _scan_lock.acquire(blocking=False):
        log.warning("Scan already in progress, skipping tick")
        return

    tickers_scanned = 0
    alerts_fired = 0
    error_msg = None

    try:
        ib = get_ib(cfg.ib_host, cfg.ib_port, cfg.screener_client_id)
        watchlist = load_watchlist(cfg.watchlist_file)

        for ticker in watchlist:
            try:
                snapshots = fetch_ticker_snapshots(ib, ticker, cfg)
                tickers_scanned += 1
                for snap in snapshots:
                    above = is_above_threshold(snap, cfg)
                    state.record_snapshot(snap)
                    if state.evaluate_alert_state(snap, above, cfg):
                        send_alert_fn(format_alert(snap))
                        alerts_fired += 1
            except Exception as e:
                log.warning(f"Error scanning {ticker}: {e}")
                error_msg = f"{ticker}: {e}"

        state.record_scan_result(success=True, tickers=tickers_scanned, alerts=alerts_fired)
        log.info(f"Scan complete: {tickers_scanned} tickers, {alerts_fired} alerts")

    except Exception as e:
        log.error(f"Scan failed: {e}")
        state.record_scan_result(
            success=False, tickers=tickers_scanned, alerts=alerts_fired, error=str(e)
        )
    finally:
        _scan_lock.release()


class ScreenerScheduler:
    def __init__(self, cfg: ScreenerConfig, state: ScreenerState, send_alert_fn):
        self._cfg = cfg
        self._state = state
        self._send_alert_fn = send_alert_fn
        self._scheduler = BackgroundScheduler(timezone="America/New_York")

    def start(self) -> None:
        self._scheduler.add_job(
            self._job,
            "interval",
            minutes=self._cfg.scan_interval_min,
            id="scan",
        )
        self._scheduler.start()
        log.info(f"Scheduler started, interval={self._cfg.scan_interval_min}m")

    def stop(self) -> None:
        self._scheduler.shutdown(wait=False)

    def trigger_now(self) -> bool:
        """Trigger an immediate scan. Returns False if one is already running."""
        if _scan_lock.locked():
            return False
        t = threading.Thread(target=self._job, daemon=True, name="manual-scan")
        t.start()
        return True

    def _job(self) -> None:
        run_scan(self._cfg, self._state, self._send_alert_fn)
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
python -m pytest tests/screener/test_scheduler.py -v
```

Expected: 7 PASSED

- [ ] **Step 5: Commit**

```bash
git add screener/scheduler.py tests/screener/test_scheduler.py
git commit -m "feat(screener): scheduler with market-hours gate and scan lock"
```

---

## Task 9: Entrypoint Wiring

**Files:**
- Create: `run_screener.py`

No unit test — verified by running the process and checking it starts cleanly.

- [ ] **Step 1: Implement `run_screener.py`**

```python
# run_screener.py
import logging
import signal
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger(__name__)


def main() -> None:
    from screener.config import load_config
    from screener.state import ScreenerState
    from screener.alert import ScreenerBot
    from screener.scheduler import ScreenerScheduler

    cfg = load_config()
    state = ScreenerState("screener.db")

    # Late-bound send callback so bot and scheduler can reference each other
    # without a circular constructor dependency.
    _bot_holder: list = []

    def send_alert(msg: str) -> None:
        if _bot_holder:
            _bot_holder[0].send(msg)

    scheduler = ScreenerScheduler(cfg, state, send_alert)
    bot = ScreenerBot(cfg, state, scheduler)
    _bot_holder.append(bot)

    bot.start()
    scheduler.start()
    log.info("Options screener running. Ctrl-C to stop.")

    def _shutdown(sig, frame) -> None:
        log.info("Shutting down screener...")
        scheduler.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)
    signal.pause()


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: Run the full test suite to confirm no regressions**

```bash
python -m pytest tests/screener/ -v
```

Expected: all tests PASSED

- [ ] **Step 3: Smoke-test startup (requires IB Gateway running on port 4002, clientId=2 free)**

```bash
python run_screener.py
```

Expected log output (within 5 seconds):
```
INFO screener.ibkr_client Screener connected to IBKR 127.0.0.1:4002 clientId=2
INFO screener.scheduler Scheduler started, interval=15m
INFO __main__ Options screener running. Ctrl-C to stop.
```

Press Ctrl-C to stop.

- [ ] **Step 4: Commit**

```bash
git add run_screener.py
git commit -m "feat(screener): entrypoint — wire scheduler and Telegram bot"
```

---

## Task 10: End-to-End Wiring Check

- [ ] **Step 1: Verify `.env` has required screener vars**

Confirm these are set in `.env` (create Telegram bot via @BotFather if needed):
```
TELEGRAM_BOT_TOKEN=<your token>
TELEGRAM_CHAT_ID=<your chat id>
SCREENER_CLIENT_ID=2
WATCHLIST_FILE=watchlist.json
```

- [ ] **Step 2: Update `watchlist.json` with real tickers you want to track**

Edit `watchlist.json` with tickers that have active options markets, e.g.:
```json
["NVAX", "SNDL", "ACMR", "OCGN", "CLOV", "MVIS", "BBIG"]
```

- [ ] **Step 3: Test `/status` command**

With the process running, send `/status` to the bot.

Expected reply:
```
Screener: ENABLED
IBKR: connected (clientId=2)
Alerts today: 0
```

- [ ] **Step 4: Test `/watchlist` command**

Send `/watchlist` to the bot. Expected: list of tickers from `watchlist.json`.

- [ ] **Step 5: Test `/scan` command**

Send `/scan` during market hours. Expected: "Scan triggered." then a scan log line.
Send `/scan` again immediately. Expected: "Scan in progress — try again shortly."

- [ ] **Step 6: Test `why TICKER` command**

Send `why NVAX` when no signal is active. Expected: "No active signal for NVAX."

- [ ] **Step 7: Final commit**

```bash
git add watchlist.json
git commit -m "chore(screener): seed watchlist with initial tickers"
```
