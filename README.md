# IBKR Trading App

A live/paper trading application that connects to Interactive Brokers via `ib_insync` and executes a multi-indicator strategy derived from the `stock-signal-testing` companion repository.

---

## 1. Overview

On each bar close the app:

1. Fetches intraday OHLCV bars from IBKR (via `reqHistoricalData`).
2. Fetches VIX, SPX, and company fundamentals from Yahoo Finance (via `yahooquery` — no IBKR market-data subscription required).
3. Runs 14 technical and macro indicators across the full price history in a single vectorized pass.
4. Computes a weighted signal sum using the optimized weights in `params/latest.json`.
5. Enters a long position if `signal_sum >= n`, a short if `signal_sum <= -n`, or stays flat.
6. Exits on take-profit, stop-loss, or end-of-day (whichever comes first).
7. Persists position state to `state.json` for crash recovery.

The 14 indicators are: SMA crossover, RSI, MACD, Bollinger Bands, VWAP, OBV, Volume Surge, VIX contrarian, P/E ratio, Debt-to-Equity, Short Interest, Advance-Decline line, McClellan Oscillator, and Relative Strength vs S&P 500.

---

## 2. Prerequisites

### Python

Python 3.10+ is required.

### Interactive Brokers account

You need an IBKR account (paper or live). Download **IB Gateway** (recommended for unattended/server use) or **Trader Workstation (TWS)** from [Interactive Brokers](https://www.interactivebrokers.com/en/trading/ibgateway-stable.php).

### Enable API access in IB Gateway

1. Log in to IB Gateway.
2. Click **Configure** (gear icon) → **Settings** → **API** → **Settings**.
3. Check **Enable ActiveX and Socket Clients**.
4. Set the **Socket port** to match your intended port (default paper: `4002`).
5. Add `127.0.0.1` to the **Trusted IP Addresses** list (or your server IP for remote access).
6. Click **OK** and restart IB Gateway if prompted.

No API key is required — IB Gateway handles authentication using your IBKR credentials at login.

### Port reference

| Mode  | IB Gateway | TWS  |
|-------|-----------|------|
| Paper | 4002      | 7497 |
| Live  | 4001      | 7496 |

---

## 3. Installation

```bash
git clone <repo-url> trading-app
cd trading-app

# Create and activate a virtual environment (recommended)
python -m venv venv
source venv/bin/activate       # Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Copy and edit the environment file
cp .env.example .env
```

Open `.env` in a text editor and fill in your values (see Section 4).

---

## 4. Configuration

All settings are controlled via `.env`. The file is never committed to git (it is in `.gitignore`).

| Variable | Default | Description |
|---|---|---|
| `IB_HOST` | `127.0.0.1` | Hostname or IP where IB Gateway is running |
| `IB_PORT` | `4002` | API port (4002 = paper IB Gateway, 4001 = live IB Gateway) |
| `IB_CLIENT_ID` | `1` | Client ID — must be unique per simultaneous connection |
| `TICKER` | `AAPL` | Stock ticker symbol to trade |
| `INTERVAL_MIN` | `5` | Bar size in minutes (must match a valid IBKR bar size) |
| `PARAMS_FILE` | `params/latest.json` | Path to the optimized strategy parameters file |
| `POSITION_SIZE` | `100.0` | Dollar amount to allocate per trade |
| `STARTING_EQUITY` | `10000.0` | Used as the denominator for daily loss % calculations |
| `MAX_DAILY_LOSS_PCT` | `0.02` | Halt new entries if daily P&L drops below this fraction of equity (e.g. `0.02` = 2%) |
| `STATE_FILE` | `state.json` | Path to the position state persistence file |
| `LOG_FILE` | `trading.log` | Path to the log file |

---

## 5. Running

Make sure IB Gateway (or TWS) is running and logged in, then:

```bash
python run.py
```

Logs are written to both stdout and `trading.log`. You will see a line like:

```
2025-01-15 09:31:03  INFO  app.trader — Bar 2025-01-15 14:30:00+00:00 close=225.1200 signal_sum=1.4832
```

Stop the app with **Ctrl+C**. It will close the IBKR connection cleanly.

---

## 6. Docker Deployment (Raspberry Pi / Server)

Build the image:

```bash
docker build -t trading-app .
```

Run with your `.env` file mounted:

```bash
docker run --rm \
  --env-file .env \
  -e IB_HOST=host.docker.internal \
  -v "$(pwd)/state.json:/app/state.json" \
  -v "$(pwd)/trading.log:/app/trading.log" \
  trading-app
```

**Note on `IB_HOST`:** When running in Docker on Linux, use the host machine's LAN IP instead of `host.docker.internal` (which is Docker Desktop-only):

```bash
-e IB_HOST=192.168.1.100
```

To run detached and auto-restart:

```bash
docker run -d --restart unless-stopped \
  --name trading-app \
  --env-file .env \
  -e IB_HOST=192.168.1.100 \
  -v "$(pwd)/state.json:/app/state.json" \
  -v "$(pwd)/trading.log:/app/trading.log" \
  trading-app
```

View logs:

```bash
docker logs -f trading-app
```

---

## 7. Switching Paper to Live

Only one variable changes. In your `.env`:

```
# Paper (IB Gateway)
IB_PORT=4002

# Live (IB Gateway)
IB_PORT=4001
```

Make sure you are logged in to a **live** session in IB Gateway before switching.

> **Warning:** Live trading uses real money. Test thoroughly on paper first and ensure your risk settings (`POSITION_SIZE`, `MAX_DAILY_LOSS_PCT`) are correct before going live.

---

## 8. Updating Strategy Parameters

The strategy weights and thresholds are stored in `params/latest.json`. To deploy a new optimization run:

1. Copy the new JSON file from the `stock-signal-testing` repo output:

   ```bash
   cp ../stock-signal-testing/results/latest.json params/latest.json
   ```

2. Restart the trading app. Parameters are loaded once at startup.

The JSON format is:

```json
{
  "weights": [w0, w1, ..., w13],   // 14 per-indicator weights
  "stop_loss": 0.03,               // exit if position down this fraction
  "take_profit": 0.06,             // exit if position up this fraction
  "n": 0.6195                      // signal threshold for entry
}
```

A weight of `0.0` effectively disables that indicator without removing it from the list.

---

## 9. Crash Recovery

The app writes position state to `state.json` after every bar. If the process crashes or is killed:

- On restart, `state.py` reads `state.json` and logs a warning that an open position was found.
- The main loop resumes monitoring that position for TP/SL/EOD exit as normal.
- No duplicate orders are placed — the app tracks position state locally rather than re-querying IBKR positions on every bar (though `broker.get_position()` is available if you need it).

If you want a clean slate (e.g. you manually closed the position in IBKR's UI), delete `state.json` before restarting.

---

## 10. IBKR Data Subscriptions

**You do not need any paid IBKR market-data subscriptions to run this app.**

| Data | Source | Subscription needed? |
|---|---|---|
| Intraday OHLCV bars for your ticker | IBKR `reqHistoricalData` | No — historical data is free for US stocks |
| VIX daily close | Yahoo Finance via `yahooquery` | No |
| SPX daily / intraday bars | Yahoo Finance via `yahooquery` | No |
| Company fundamentals (P/E, D/E, short interest, etc.) | Yahoo Finance via `yahooquery` | No |

`reqHistoricalData` is used in polling mode (one request per bar) rather than a streaming subscription, which avoids the need for a live data subscription. IBKR does impose pacing limits (max ~60 historical data requests per 10 minutes per client ID), but at 5-minute bars this app makes only one request per bar, well within limits.
