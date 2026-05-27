# Options Flow Screener — Design Spec

**Date:** 2026-05-26  
**Status:** Approved  

---

## Overview

A small-cap call options flow screener that runs every 15 minutes during US market hours, detects unusual intraday volume against prior open interest, and delivers real-time alerts via Telegram. Lives inside the existing `trading-app` repo as a new `screener/` module with its own entrypoint.

---

## Architecture

### New files

```
trading-app/
  screener/
    __init__.py
    config.py          # screener env vars, thresholds, watchlist path
    ibkr_client.py     # IB session lifecycle: connect, reconnect, clientId=2
    universe.py        # loads watchlist.json; optional price/sector filters later
    options.py         # contract discovery (reqSecDefOptParams) + snapshot requests
    signal.py          # volume/OI ratio scoring and threshold evaluation
    alert.py           # Telegram send + interactive command handler
    state.py           # SQLite persistence: snapshots + alert_state
    scheduler.py       # APScheduler market-hours cron, separate from Telegram thread
  watchlist.json       # ["NVAX", "ACMR", "SNDL", ...]
  run_screener.py      # entrypoint (parallel to run.py)
```

### Process model

`run_screener.py` starts two concurrent components in the same OS process:

- **Scheduler thread** — APScheduler background scheduler, fires scan job every `SCAN_INTERVAL_MIN` minutes during NYSE regular session hours (09:30–16:00 America/New_York, Mon–Fri, excluding NYSE market holidays). Holiday detection uses the `exchange_calendars` library (`xcals.get_calendar("XNYS")`). Owns the IBKR session.
- **Telegram event loop** — `python-telegram-bot` runs its own asyncio event loop on a dedicated thread. Handles bot polling and command replies independently.

Telegram polling failures do not block scans. Scheduler errors are caught, logged, and written to `state.py` for `/status` reporting — they do not crash the bot.

### Scan serialization

Scans are single-flight. A `threading.Event` (or equivalent lock) marks whether a scan is in progress. If `/scan` is received while a scan is already running, the bot replies "Scan in progress — try again shortly." and takes no action. The scheduler skips a tick the same way if the prior scan has not finished. This prevents concurrent `reqMktData`/chain requests on the same IBKR client and duplicate alerts.

### IBKR isolation

Uses `clientId=2` (trader uses `clientId=1`). `ibkr_client.py` owns connection/reconnect logic and exposes a single `get_ib() -> IB` function — same pattern as the existing `broker.py`.

---

## Data Flow (per scan tick)

1. **`scheduler.py`** fires the scan job.
2. **`universe.py`** loads `watchlist.json` → list of tickers.
3. For each ticker, **`options.py`** via **`ibkr_client.py`**:
   a. Fetch current stock price via `reqMktData` snapshot.
   b. `reqSecDefOptParams` → available expirations and strikes.
   c. Filter: calls only, `DTE <= MAX_DTE` (default 45), strikes within `±STRIKE_BAND_PCT` (default ±10%) of current price.
   d. Cap at `MAX_CONTRACTS_PER_TICKER` (default 30) to avoid dense weekly chains.
   e. Batch `reqMktData` snapshots with generic tick `"101"` → `openInterest`, `volume`, `bid`, `ask` per contract.
4. **`signal.py`** scores each contract:
   - `vol_oi_ratio = volume / max(open_interest, 1)`
   - `mid_price = (bid + ask) / 2`
   - `premium_traded = mid_price * volume * 100`
   - **Alert condition:** all of the following must be true:
     - `vol_oi_ratio >= VOLUME_OI_RATIO_THRESHOLD` (default 3.0)
     - `volume >= MIN_VOLUME` (default 500)
     - `open_interest >= MIN_OI` (default 200)
     - `premium_traded >= MIN_PREMIUM` (default 10000; set 0 to disable)
5. **`state.py`** persists raw snapshot, evaluates re-arm logic, returns list of contracts to alert.
6. **`alert.py`** sends Telegram message for each newly-armed alert.

---

## Signal & Alert State

### Re-arm rule

A contract is **suppressed** (`armed=FALSE`) after its first alert. It re-arms when both:
- `consecutive_below_scans >= REARM_SCANS` (default 3) — requires N consecutive scans below threshold, not just one noisy print
- `now - last_above_threshold_at >= ALERT_COOLDOWN_MIN` (default 60 min)

`last_above_threshold_at` is updated to the current scan time on **every** scan where the contract is above threshold — whether armed or suppressed. This means the cooldown clock always measures from the most recent observed spike, not from the original alert. If a contract stays above threshold for an extended period, it cannot re-arm during that activity; it can only re-arm after the signal has been genuinely quiet for the cooldown duration. A scan above threshold while suppressed also resets `consecutive_below_scans` to 0.

---

## SQLite Schema (`screener.db`)

### `snapshots` (append-only)

| Column | Type | Notes |
|---|---|---|
| `id` | INTEGER PRIMARY KEY | simple row addressing |
| `ticker` | TEXT | |
| `expiry` | TEXT | YYYY-MM-DD |
| `strike` | REAL | |
| `right` | TEXT | always "C" for v1 |
| `open_interest` | INTEGER | |
| `volume` | INTEGER | |
| `mid_price` | REAL | (bid+ask)/2 |
| `premium_traded` | REAL | mid * volume * 100 |
| `stock_price` | REAL | at scan time |
| `stock_pct_change` | REAL | vs prior close |
| `scanned_at` | TIMESTAMP | UTC |

### `alert_state` (upserted per contract)

| Column | Type | Notes |
|---|---|---|
| `ticker` | TEXT | |
| `expiry` | TEXT | |
| `strike` | REAL | |
| `right` | TEXT | |
| `first_alerted_at` | TIMESTAMP | |
| `last_alerted_at` | TIMESTAMP | for dedupe and `/status` |
| `last_above_threshold_at` | TIMESTAMP | drives cooldown clock |
| `consecutive_below_scans` | INTEGER | default 0 |
| `armed` | BOOLEAN | TRUE = ready to alert; FALSE = suppressed until re-arm conditions met |
| PRIMARY KEY | composite | (ticker, expiry, strike, right) |

---

## Telegram Bot

### Alert message format

```
🚨 NVAX — unusual call flow
2026-06-20 8C | 25 DTE
Vol 4,200 | OI 610 | Vol/OI 6.9×
Premium ~$47,000 | Stock $7.84 (+1.2%)
Seen 10:45 ET
```

### Commands

| Command | Response |
|---|---|
| `why NVAX` | All contracts for NVAX whose **latest snapshot is still above threshold** (not just alerted-today), each labelled `NVAX 2026-06-20 8C`, with full snapshot data from `state.py`. If no contracts are currently above threshold, replies "No active signal for NVAX." |
| `/scan` | Trigger immediate out-of-schedule scan |
| `/status` | See below |
| `/watchlist` | Lists all tickers in `watchlist.json` |

### `/status` output

```
Screener: ENABLED
IBKR: connected (clientId=2)
Last scan: 10:45 ET ✓ (12 tickers, 3 alerts)
Last error: 10:30 ET — NVAX contract qualify timeout
Alerts today: 5
```

Reports: screener enabled/disabled, IBKR connection state, last successful scan timestamp + ticker/alert counts, last failed scan timestamp + error summary, total alerts fired today.

---

## New dependencies

- `apscheduler` — scheduler
- `python-telegram-bot` — Telegram bot
- `exchange_calendars` — NYSE trading day/holiday calendar

---

## Config (`.env` additions — all additive)

```env
# Telegram
TELEGRAM_BOT_TOKEN=...
TELEGRAM_CHAT_ID=...

# IBKR (screener uses clientId=2)
SCREENER_CLIENT_ID=2

# Watchlist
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

# Alert re-arm
ALERT_COOLDOWN_MIN=60
REARM_SCANS=3

# Kill switch
SCREENER_ENABLED=true
```

---

## Error Handling

- IBKR disconnects: `ibkr_client.py` reconnects automatically (same pattern as `broker.py`).
- Contract qualify failures: log warning, skip contract, record error in `state.py` for `/status`.
- `reqMktData` returning no data: skip contract, do not alert.
- Telegram send failure: log warning, retry once; if still failing, continue scan (alerts are not blocking).
- All scan errors are caught at the scheduler level — an exception in one ticker's scan does not abort the rest.

---

## Out of Scope (v1)

- Put options (calls only)
- Earnings calendar filtering
- Auto-trading on the signal
- Dynamic watchlist updates at runtime
- Historical backtesting of the signal
