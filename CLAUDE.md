# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Running the app

```bash
# First-time setup
cp .env.example .env   # then edit .env with your values
pip install -r requirements.txt

# Run directly (reads TRADING_MODE from .env)
python run.py

# Or use run.sh — the recommended entry point for managed operation
./run.sh               # start trader (mode from .env)
./run.sh --trade stock
./run.sh --trade crypto
./run.sh --status      # show PID, config, params Sharpe
./run.sh --reload      # send SIGHUP to hot-reload params (no restart)
./run.sh --stop
```

Both stock and crypto modes use **IB Gateway** (or TWS) — no third-party exchange keys needed. Paper trading uses port `4002`, live uses `4001`.

**Stock mode** `.env`:
```
TRADING_MODE=stock
TICKER=AAPL
PARAMS_FILE=params/latest.json
```

**Crypto mode** `.env`:
```
TRADING_MODE=crypto
TICKER=BTC
CRYPTO_CURRENCY=USD
PARAMS_FILE=params/crypto_latest.json
```
IBKR supports: BTC, ETH, LTC, BCH, XRP. Crypto trades 24/7.

```bash
# Docker (recommended for Pi/server)
docker build -t trading-app .
docker run --rm --env-file .env -e IB_HOST=host.docker.internal \
  -v "$(pwd)/state.json:/app/state.json" \
  -v "$(pwd)/trading.log:/app/trading.log" \
  trading-app
```

## Optimize → Deploy → Reload workflow (`run.sh`)

`run.sh` orchestrates the full cycle: optimize params in `stock-signal-testing`,
validate the candidate, atomically deploy to the live file, then signal the
running trader to reload without a restart.

```bash
./run.sh --workflow stock    # optimize → deploy → reload stock trader
./run.sh --workflow crypto   # optimize → deploy → reload crypto trader
./run.sh --workflow all      # both sequentially

./run.sh --optimize stock    # run optimizer only, write candidate file
./run.sh --optimize crypto
./run.sh --deploy stock      # validate candidate → deploy to live file
./run.sh --deploy crypto
```

**Candidate file pattern** — the optimizer never writes directly to the live
params file. It writes to a `.candidate.json` sibling first:

```
params/latest.candidate.json      → validated → params/latest.json
params/crypto_latest.candidate.json → validated → params/crypto_latest.json
```

`deploy_params` in `run.sh` validates the candidate's Sharpe against
`MIN_SHARPE` (default `0.5`) before moving it. If validation fails the live
file is untouched. The helper logic is in `scripts/validate_params.py` and
is tested in `tests/test_workflow.py`.

**SIGHUP hot-reload** — after a successful deploy, `run.sh --reload` (or the
trading-agent's `deploy_tool.py`) sends `SIGHUP` to the trader PID. The
trader's `_setup_sighup_reload()` handler reloads `PARAMS_FILE` from disk
at the next bar boundary without dropping the IBKR connection or losing
position state.

**Mode isolation** — `run.sh --trade crypto` (and the workflow commands)
override `TRADING_MODE`, `TICKER`, and `PARAMS_FILE` together in a temp env
so a crypto run never accidentally loads stock params from `.env`.

## Watchlist updater (`scripts/update_watchlist.py`)

One run of `./run.sh --update-watchlist` executes the screener once and
produces two artifacts: `watchlist.json` (strict 4-of-4 gate) and
`research_watchlist.json` (3-of-4 near-passes with per-ticker metadata).

```bash
./run.sh --update-watchlist
```

**Production policy (`watchlist.json`) — strict gate with keep-previous:**
- Only tickers with `passed_screen=True` are candidates.
- If `passes >= WATCHLIST_MIN_PASSES` (default 3): replace `watchlist.json` with
  `passes[:WATCHLIST_MAX_SIZE]` (default 20), sorted by composite score.
- If `passes < WATCHLIST_MIN_PASSES` **and** `watchlist.json` exists: keep the
  file unchanged and exit 0 with a warning. The watchlist is intentionally stale.
- If `passes < WATCHLIST_MIN_PASSES` **and** `watchlist.json` is missing (cold
  start): write whatever passes exist — a dead start is worse than a small list.
- Removals are classified in the log as `failed_gate` (didn't pass screen) or
  `crowded_out` (passed but fell outside the top-N cap).

**Research policy (`research_watchlist.json`) — per-bucket keep-previous:**
- Captures tickers where exactly 3-of-4 criteria pass (near-passes), grouped by
  the single `missing_criterion` (`clustered_insider`, `nav_discount`, `solvency`,
  `credit_proxy`).
- Each bucket is updated independently: if a bucket has `>= RESEARCH_MIN_PASSES`
  (default 3) fresh candidates it replaces that bucket; otherwise the previous
  bucket is kept. File-missing cold start always writes regardless of count.
- Output is a flat JSON array sorted by `missing_criterion` ASC, `composite_score` DESC.
- Each entry includes: `ticker`, `composite_score`, `missing_criterion`,
  `insider_count`, `flag_nav_discount`, `flag_solvent`, `flag_low_rating`,
  `price_to_book`, `altman_z`, `credit_zone`, `screened_at`.

**Log prefix convention** (grep-friendly):
```
production: Updating watchlist: 5 → 3 tickers
research [clustered_insider]: Updating bucket: 8 → 12 tickers
research [nav_discount]: Pass count 1 < MIN_PASSES 3 — keeping 6 ticker(s)
```

**Scheduling (recommended cron — Sunday 6am ET):**
```
0 6 * * 0  cd /path/to/trading-app && ./run.sh --update-watchlist
```
Output goes to `watchlist_update.log` automatically (separate from `trading.log` so weekly failures are easy to spot). Override with `WATCHLIST_LOG=/path/to/file`.

**Env vars (all optional with defaults):**

| Variable | Default | Description |
|---|---|---|
| `WATCHLIST_TIER` | `micro` | Market-cap tier(s) to screen (comma-separated) |
| `WATCHLIST_MIN_PASSES` | `3` | Minimum passes required to update production file |
| `WATCHLIST_MAX_SIZE` | `20` | Maximum tickers kept in production file |
| `WATCHLIST_FILE` | `watchlist.json` | Production output path |
| `RESEARCH_WATCHLIST_FILE` | `research_watchlist.json` | Research output path |
| `RESEARCH_MIN_PASSES` | `3` | Minimum per-bucket passes to replace a bucket |
| `RESEARCH_MAX_SIZE` | `20` | Maximum entries per bucket in research file |

Exit 0 on success (including keep-previous). Exit 1 on technical failure.
Tests: `tests/test_update_watchlist.py`.

## Architecture

The app polls IBKR on each bar close (default: 5-minute bars) and executes a signal-driven long/short strategy on a single ticker. Both modes go through the same `broker.py` and `feed.py` — the mode branches on contract type and data options, not on separate modules.

**Data flow per bar:**
1. `feed.py` pulls intraday OHLCV bars via `ib_insync.reqHistoricalData` (`useRTH=True` for stocks, `useRTH=False` for crypto). Context data: stock mode fetches VIX/SPX/fundamentals/daily bars from yahooquery; crypto mode fetches daily bars from IBKR and VIX/SPX from yahooquery (fundamentals are empty — P/E etc. don't exist for crypto).
2. `strategy.py` calls `compute_with_breakdown(price_df, ctx, weights)` — returns `(signal_sum, breakdown)` where `breakdown` is a per-indicator list of `{name, raw, weight, contribution, zeroed}`. Toggle the per-bar breakdown log with `SIGNAL_LOG_DETAIL=0`.
3. `trader.py` compares `signal_sum` against threshold `n`: `>= n` → BUY, `<= -n` → SELL. Params are read from the mutable `_params` dict on every bar so a SIGHUP mid-session takes effect immediately.
4. `risk.py` gates entries: checks market hours (stock: Mon–Fri 9:30–16:00 ET; crypto: always open 24/7), EOD force-exit (stock only), and daily loss limit.
5. `broker.py` submits market orders. `get_contract()` returns a `Stock` or `Crypto` ib_insync contract based on `TRADING_MODE`.
6. `state.py` atomically writes position state to `state.json` after every bar for crash recovery. Includes `account_type` (`"paper"` / `"live"`) and `trading_mode` stamped at startup.
7. `ledger.py` appends one JSON Lines record to `trades.jsonl` on every trade close — gross/net P&L, commission, exit reason, cumulative P&L. Never raises; a write failure is logged but does not interrupt the loop.

**The 14 indicators** (each returns -1/0/1) in column order: SMA crossover, RSI, MACD, Bollinger Bands, VWAP, OBV, Volume Surge, VIX contrarian, P/E ratio, Debt-to-Equity, Short Interest, Advance-Decline line, McClellan Oscillator, Relative Strength vs S&P 500.

In **crypto mode**, indicators 7–13 receive empty/irrelevant context and return 0. `params/crypto_latest.json` zeros their weights. Only the 7 price-based indicators (0–6) are active.

**Strategy parameters:**
- Stock: `params/latest.json` — optimized from `stock-signal-testing`
- Crypto: `params/crypto_latest.json` — equal weight 1.0 on indicators 0–6, `n=2.0`, `SL=4%`, `TP=8%`

## Commission model

`broker.compute_commission(trade_value)` implements IBKR's crypto fee schedule:
- **Rate**: 0.18% of trade value (conservative end of the 0.12–0.18% range)
- **Minimum**: $1.75 per order
- **Cap**: 1% of trade value (only applies above $175 trade value; 0.18% never hits it)

Commission is deducted from `net_pnl` in `_exit_position` (both entry and exit legs). Returns `0.0` in stock mode — add stock commission logic there if needed.

**Practical implication**: at `POSITION_SIZE=100`, round-trip commission = $3.50 (3.5%). The `crypto_latest.json` params use `TP=8%, SL=4%` to ensure profitable trades clear the friction. Optimize params in `stock-signal-testing` with commission included before deploying.

## Key design constraints

- `indicators.py` is a verbatim copy from the `stock-signal-testing` companion repo — do not refactor its interface without keeping both in sync.
- Stock mode uses polling (`reqHistoricalData` once per bar) to avoid a live data subscription. IBKR pacing limit is ~60 requests/10 min; at 5m bars this is ~12/10 min — do not add more historical data requests in the hot loop.
- `broker.py` uses a module-level `_ib` singleton; `get_ib()` reconnects automatically if the connection drops.
- All config comes from `.env` via `app/config.py` — there are no hardcoded values elsewhere.
- Crypto spot positions on IBKR are long-only by nature. The short entry path executes a SELL (reducing or selling the base currency). Only use short signals if you have an IBKR account that supports crypto margin/short selling.

---

## Options Screener (`screener/`)

A separate process that scans a watchlist of small-cap tickers every 15 minutes during NYSE market hours, detects unusual intraday call-options volume against prior open interest, and fires real-time Telegram alerts.

### Running the screener

```bash
# Add screener vars to .env (see .env.example — all additive, no trader vars affected)
python run_screener.py
```

Requires a Telegram bot token and chat ID, plus IB Gateway running on the same host.

### Signal

```
vol_oi_ratio = volume / max(open_interest, 1)
premium_traded = mid_price * volume * 100
```

Alert fires when **all four** conditions hold:
- `vol_oi_ratio >= VOLUME_OI_RATIO_THRESHOLD` (default 3.0)
- `volume >= MIN_VOLUME` (default 500)
- `open_interest >= MIN_OI` (default 200)
- `premium_traded >= MIN_PREMIUM` (default 10000; set 0 to disable)

Only call options, DTE ≤ 45, strikes within ±10% of the current stock price.

### Alert format

```
🚨 NVAX — unusual call flow
2026-06-20 8C | 25 DTE
Vol 4,200 | OI 610 | Vol/OI 6.9×
Premium ~$47,000 | Stock $7.84 (+1.2%)
Seen 10:45 ET
```

### Telegram commands

| Command | What it does |
|---|---|
| `why TICKER` | Show all contracts for TICKER whose latest snapshot is still above threshold |
| `/scan` | Trigger an immediate out-of-schedule scan |
| `/status` | IBKR connection, last scan summary, last error, alerts today |
| `/watchlist` | List all tickers in `watchlist.json` |

### Re-arm logic

A contract is suppressed after its first alert and re-arms only when **both** conditions are met:
- `consecutive_below_scans >= REARM_SCANS` (default 3) — N consecutive scans below threshold
- `elapsed >= ALERT_COOLDOWN_MIN` (default 60 min) — measured from the **most recent** above-threshold scan, not the original alert

A scan that finds the contract above threshold while suppressed advances `last_above_threshold_at` and resets the consecutive-below counter, restarting the cooldown clock.

### File map

```
screener/
  config.py       — ScreenerConfig dataclass, load_config() from env
  signal.py       — ContractSnapshot dataclass, is_above_threshold()
  state.py        — SQLite persistence: snapshots, alert_state, scan_results
  universe.py     — load_watchlist(path) → list[str]
  ibkr_client.py  — get_ib() singleton (clientId=2), is_connected() read-only helper
  options.py      — fetch_ticker_snapshots(): stock price, chain params, batch reqMktData
  alert.py        — format_alert(), ScreenerBot (Telegram handler + sender)
  scheduler.py    — is_market_open(), run_scan(), ScreenerScheduler (APScheduler)
run_screener.py   — entrypoint; wires state + scheduler + bot, handles SIGINT/SIGTERM
watchlist.json    — ["NVAX", "ACMR", "SNDL", "OCGN", "CLOV"]
```

### Architecture notes

- **Two threads:** APScheduler background thread owns the IBKR session; Telegram bot runs its own asyncio event loop on a daemon thread. They never share the IBKR session — the bot reads connection state via `is_connected()` (read-only, no mutation), not `get_ib()`.
- **Scan serialization:** `_scan_lock` (module-level `threading.Lock`) prevents concurrent scans. `trigger_now()` returns `"running"` if locked, `"market_closed"` if outside NYSE hours, `"triggered"` otherwise.
- **SQLite WAL mode** is enabled so Telegram reads (`/status`, `why`) don't block during a scan's writes.
- **DB path** is anchored to the repo root via `Path(__file__).parent / "screener.db"` — not CWD-dependent.
- **Circular dependency** (scheduler needs bot for `send_alert`; bot needs scheduler for `/scan`) is broken with a `_bot_holder: list` capture pattern in `run_screener.py`.
- **clientId=2** isolates the screener from the trader (clientId=1). Both can run simultaneously against the same IB Gateway.

### Screener config (`.env` additions)

| Variable | Default | Description |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | Bot token from @BotFather |
| `TELEGRAM_CHAT_ID` | — | Your Telegram user/chat ID |
| `SCREENER_CLIENT_ID` | `2` | IBKR client ID for screener connection |
| `WATCHLIST_FILE` | `watchlist.json` | Path to JSON array of ticker symbols |
| `VOLUME_OI_RATIO_THRESHOLD` | `3.0` | Minimum vol/OI ratio to alert |
| `MIN_VOLUME` | `500` | Minimum intraday volume |
| `MIN_OI` | `200` | Minimum open interest |
| `MIN_PREMIUM` | `10000` | Minimum premium traded ($); set 0 to disable |
| `MAX_DTE` | `45` | Maximum days to expiry |
| `STRIKE_BAND_PCT` | `0.10` | ±% band around current price for strike filter |
| `MAX_CONTRACTS_PER_TICKER` | `30` | Cap on contracts fetched per ticker per scan |
| `SCAN_INTERVAL_MIN` | `15` | Minutes between scheduled scans |
| `ALERT_COOLDOWN_MIN` | `60` | Minutes since last spike before re-arm is allowed |
| `REARM_SCANS` | `3` | Consecutive below-threshold scans required to re-arm |
| `SCREENER_ENABLED` | `true` | Kill switch — set `false` to silence alerts without stopping the process |

### Tests

```bash
pytest tests/screener/ -q   # 58 tests, all unit/integration (real SQLite, no mocks)
```
