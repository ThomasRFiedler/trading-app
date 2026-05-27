#!/usr/bin/env bash
# =============================================================================
# run.sh — Trading app orchestration
#
# Usage:
#   ./run.sh                        Start stock trader (reads TRADING_MODE from .env)
#   ./run.sh --workflow stock       Optimize → deploy → reload/start stock trader
#   ./run.sh --workflow crypto      Optimize → deploy → reload/start crypto trader
#   ./run.sh --workflow all         Both workflows sequentially
#   ./run.sh --optimize stock       Run optimizer only (no deploy/trade)
#   ./run.sh --optimize crypto
#   ./run.sh --deploy stock         Validate + deploy latest params only
#   ./run.sh --deploy crypto
#   ./run.sh --trade stock          Start trader in stock mode
#   ./run.sh --trade crypto         Start trader in crypto mode
#   ./run.sh --reload               Send SIGHUP to live trader (hot-reload params)
#   ./run.sh --stop                 Gracefully stop the trader
#   ./run.sh --status               Show trader PID and current .env config
#   ./run.sh --update-watchlist     Run microcap screener → update watchlist.json
#
# The workflow stages:
#   1. optimize  – run SNES optimization in stock-signal-testing
#   2. deploy    – validate Sharpe threshold, atomically copy params file
#   3. reload    – SIGHUP the running trader (or start it if not running)
# =============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SIGNAL_TESTING_DIR="$(realpath "$SCRIPT_DIR/../stock-signal-testing")"
PARAMS_DIR="$SCRIPT_DIR/params"
PID_FILE="$SCRIPT_DIR/trader.pid"
LOG_FILE="${LOG_FILE:-$SCRIPT_DIR/trading.log}"

# ── Configurable defaults (override via environment) ─────────────────────────
STOCK_TICKER="${STOCK_TICKER:-AAPL}"
CRYPTO_TICKER="${CRYPTO_TICKER:-BTC}"
GENERATIONS="${GENERATIONS:-200}"
POPSIZE="${POPSIZE:-50}"
MIN_TRADES="${MIN_TRADES:-5}"
POSITION_SIZE="${POSITION_SIZE:-1000}"
MIN_SHARPE="${MIN_SHARPE:-0.5}"           # Minimum test Sharpe to accept new params

# ── Helpers ───────────────────────────────────────────────────────────────────
RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'

log()  { echo -e "${CYAN}[run.sh]${NC} $*"; }
ok()   { echo -e "${GREEN}[run.sh]${NC} $*"; }
warn() { echo -e "${YELLOW}[run.sh]${NC} $*"; }
die()  { echo -e "${RED}[run.sh] ERROR:${NC} $*" >&2; exit 1; }

require_signal_testing() {
    [[ -d "$SIGNAL_TESTING_DIR" ]] || die "stock-signal-testing not found at $SIGNAL_TESTING_DIR"
    [[ -f "$SIGNAL_TESTING_DIR/optimize.py" ]] || die "optimize.py not found in $SIGNAL_TESTING_DIR"
}

# ── Trader process management ─────────────────────────────────────────────────
trader_pid() {
    if [[ -f "$PID_FILE" ]]; then
        local pid
        pid=$(cat "$PID_FILE")
        if kill -0 "$pid" 2>/dev/null; then
            echo "$pid"
            return 0
        fi
        rm -f "$PID_FILE"
    fi
    return 1
}

stop_trader() {
    local pid
    if pid=$(trader_pid); then
        log "Stopping trader (PID $pid)..."
        kill -TERM "$pid"
        local i=0
        while kill -0 "$pid" 2>/dev/null && (( i++ < 10 )); do sleep 1; done
        kill -0 "$pid" 2>/dev/null && kill -KILL "$pid" || true
        rm -f "$PID_FILE"
        ok "Trader stopped."
    else
        warn "No running trader found."
    fi
}

reload_trader() {
    local pid
    if pid=$(trader_pid); then
        log "Sending SIGHUP to trader (PID $pid) — hot-reloading params..."
        kill -HUP "$pid"
        ok "SIGHUP sent. Params will reload at the next bar."
    else
        warn "No running trader found — nothing to reload."
        return 1
    fi
}

start_trader() {
    local mode="${1:-stock}"
    local env_file="$SCRIPT_DIR/.env"
    [[ -f "$env_file" ]] || die ".env not found. Run: cp .env.example .env"

    # Patch mode-sensitive vars in a temp env so we don't mutate .env on disk.
    # TRADING_MODE, TICKER, and PARAMS_FILE must all agree or the trader loads
    # the wrong contract and the wrong params file.
    local tmp_env
    tmp_env=$(mktemp)
    grep -v -E "^(TRADING_MODE|TICKER|PARAMS_FILE)=" "$env_file" > "$tmp_env"
    if [[ "$mode" == "crypto" ]]; then
        echo "TRADING_MODE=crypto"                         >> "$tmp_env"
        echo "TICKER=${CRYPTO_TICKER}"                     >> "$tmp_env"
        echo "PARAMS_FILE=params/crypto_latest.json"       >> "$tmp_env"
    else
        echo "TRADING_MODE=stock"                          >> "$tmp_env"
        echo "TICKER=${STOCK_TICKER}"                      >> "$tmp_env"
        echo "PARAMS_FILE=params/latest.json"              >> "$tmp_env"
    fi

    log "Starting $mode trader..."
    cd "$SCRIPT_DIR"
    # Source the patched env into the environment, then launch
    set -a; source "$tmp_env"; set +a
    rm -f "$tmp_env"

    nohup python3 run.py >> "$LOG_FILE" 2>&1 &
    local pid=$!
    echo "$pid" > "$PID_FILE"
    ok "Trader started (PID $pid, mode=$mode). Logs: $LOG_FILE"
}

reload_or_start() {
    local mode="${1:-stock}"
    if reload_trader 2>/dev/null; then
        return 0
    fi
    start_trader "$mode"
}

# ── Param deployment ──────────────────────────────────────────────────────────
deploy_params() {
    local src="$1"   # candidate JSON from optimizer
    local dst="$2"   # target params file in trading-app/params/

    [[ -f "$src" ]] || die "Candidate params file not found: $src"

    # Validate Sharpe threshold via the standalone helper (testable in isolation)
    log "Validating params: $src"
    local sharpe
    sharpe=$(python3 "$SCRIPT_DIR/scripts/validate_params.py" "$src" "$MIN_SHARPE") || {
        warn "Params rejected — Sharpe $sharpe < minimum $MIN_SHARPE. Keeping existing params."
        return 1
    }
    ok "Params accepted (Sharpe $sharpe >= $MIN_SHARPE)."

    # Atomic deploy (write to .new, then rename)
    cp "$src" "${dst}.new"
    mv "${dst}.new" "$dst"
    ok "Deployed: $src → $dst"
}

# ── Optimize ──────────────────────────────────────────────────────────────────
optimize_stock() {
    require_signal_testing
    # Write to a candidate file — deploy_params validates it before touching the live file.
    local candidate="$PARAMS_DIR/latest.candidate.json"
    log "Optimizing stock params for $STOCK_TICKER → $candidate"
    (
        cd "$SIGNAL_TESTING_DIR"
        python3 optimize.py "$STOCK_TICKER" \
            --time-frame 60d \
            --generations "$GENERATIONS" \
            --popsize     "$POPSIZE" \
            --min-trades  "$MIN_TRADES" \
            --position-size "$POSITION_SIZE" \
            --save "$candidate"
    )
    ok "Stock optimization complete."
}

optimize_crypto() {
    require_signal_testing
    local candidate="$PARAMS_DIR/crypto_latest.candidate.json"
    log "Optimizing crypto params for $CRYPTO_TICKER → $candidate"
    (
        cd "$SIGNAL_TESTING_DIR"
        python3 optimize.py "$CRYPTO_TICKER" \
            --crypto \
            --time-frame 60d \
            --generations "$GENERATIONS" \
            --popsize     "$POPSIZE" \
            --min-trades  "$MIN_TRADES" \
            --position-size "$POSITION_SIZE" \
            --save "$candidate"
    )
    ok "Crypto optimization complete."
}

# ── Workflows ─────────────────────────────────────────────────────────────────
workflow_stock() {
    log "=== Stock Workflow: optimize → deploy → reload ==="
    optimize_stock
    deploy_params "$PARAMS_DIR/latest.candidate.json" "$PARAMS_DIR/latest.json" || true
    reload_or_start stock
    ok "=== Stock workflow complete ==="
}

workflow_crypto() {
    log "=== Crypto Workflow: optimize → deploy → reload ==="
    optimize_crypto
    deploy_params "$PARAMS_DIR/crypto_latest.candidate.json" "$PARAMS_DIR/crypto_latest.json" || true
    reload_or_start crypto
    ok "=== Crypto workflow complete ==="
}

workflow_all() {
    workflow_stock
    echo ""
    workflow_crypto
}

# ── Status ────────────────────────────────────────────────────────────────────
show_status() {
    echo ""
    echo "  ── Trader process ──────────────────────────────────────"
    local pid
    if pid=$(trader_pid); then
        ok "  Running (PID $pid)"
    else
        warn "  Not running"
    fi
    echo ""
    echo "  ── .env config ─────────────────────────────────────────"
    if [[ -f "$SCRIPT_DIR/.env" ]]; then
        grep -E "^(TRADING_MODE|TICKER|IB_PORT|PARAMS_FILE|POSITION_SIZE)" "$SCRIPT_DIR/.env" \
            | sed 's/^/  /'
    else
        warn "  .env not found"
    fi
    echo ""
    echo "  ── Params files ────────────────────────────────────────"
    for f in "$PARAMS_DIR"/*.json; do
        [[ -f "$f" ]] || continue
        local sharpe
        sharpe=$(python3 -c "import json; p=json.load(open('$f')); print(f\"{p.get('sharpe',0):.4f}\")" 2>/dev/null || echo "?")
        printf "  %-40s  sharpe=%s\n" "$(basename "$f")" "$sharpe"
    done
    echo ""
}

# ── Entry point ───────────────────────────────────────────────────────────────
case "${1:-}" in
    --workflow)
        case "${2:-all}" in
            stock)  workflow_stock  ;;
            crypto) workflow_crypto ;;
            all)    workflow_all    ;;
            *) die "Unknown workflow mode '${2}'. Use: stock | crypto | all" ;;
        esac ;;
    --optimize)
        case "${2:-stock}" in
            stock)  optimize_stock  ;;
            crypto) optimize_crypto ;;
            *) die "Unknown optimize mode '${2}'. Use: stock | crypto" ;;
        esac ;;
    --deploy)
        case "${2:-stock}" in
            stock)  deploy_params "$PARAMS_DIR/latest.candidate.json"        "$PARAMS_DIR/latest.json" ;;
            crypto) deploy_params "$PARAMS_DIR/crypto_latest.candidate.json" "$PARAMS_DIR/crypto_latest.json" ;;
            *) die "Unknown deploy mode '${2}'. Use: stock | crypto" ;;
        esac ;;
    --trade)
        start_trader "${2:-stock}" ;;
    --reload)
        reload_trader ;;
    --stop)
        stop_trader ;;
    --status)
        show_status ;;
    --update-watchlist)
        log "Running microcap screener → updating watchlist.json..."
        WATCHLIST_LOG="${WATCHLIST_LOG:-$SCRIPT_DIR/watchlist_update.log}"
        python3 "$SCRIPT_DIR/scripts/update_watchlist.py" >> "$WATCHLIST_LOG" 2>&1
        rc=$?
        if [[ $rc -eq 0 ]]; then
            ok "Watchlist update finished. Log: $WATCHLIST_LOG"
        else
            die "Watchlist update failed (exit $rc). See: $WATCHLIST_LOG"
        fi
        ;;
    --help|-h)
        sed -n '2,20p' "$0" | sed 's/^# //' | sed 's/^#//'
        ;;
    "")
        # Default: start trader using whatever TRADING_MODE is in .env
        source "$SCRIPT_DIR/.env" 2>/dev/null || true
        start_trader "${TRADING_MODE:-stock}"
        ;;
    *)
        die "Unknown option '${1}'. Run ./run.sh --help for usage."
        ;;
esac
