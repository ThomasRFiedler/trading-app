#!/usr/bin/env python3
"""
scripts/update_watchlist.py

Run the microcap deep-value screener against the micro-cap universe and
update watchlist.json with the top passing tickers.

Policy (strict gate with keep-previous fallback):
  - Only tickers with passed_screen=True are candidates.
  - If len(passes) >= WATCHLIST_MIN_PASSES: atomically replace watchlist.json
    with passes[:WATCHLIST_MAX_SIZE], sorted by the screener's composite score.
  - If len(passes) < WATCHLIST_MIN_PASSES AND watchlist.json exists:
    keep the existing file unchanged; exit 0 with a warning.
  - If len(passes) < WATCHLIST_MIN_PASSES AND watchlist.json is missing (cold
    start): write whatever passes exist — a dead start is worse than a small list.
  - On update: log added/removed tickers, classifying each removal as:
      failed_gate  — ticker was in old list but did not pass the new screen
      crowded_out  — ticker passed but fell outside the top MAX_WATCHLIST cap

Exit codes:
  0 — ran successfully (including keep-previous soft path)
  1 — technical failure (import error, screener crash, write error)
"""
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

# ---------------------------------------------------------------------------
# Path setup
# ---------------------------------------------------------------------------
REPO_ROOT          = Path(__file__).resolve().parent.parent
SIGNAL_TESTING_DIR = REPO_ROOT.parent / "stock-signal-testing"

if str(SIGNAL_TESTING_DIR) not in sys.path:
    sys.path.insert(0, str(SIGNAL_TESTING_DIR))

from dotenv import load_dotenv
load_dotenv(REPO_ROOT / ".env")

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [update_watchlist] %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Config (all overridable via env)
# ---------------------------------------------------------------------------
WATCHLIST_TIER       = os.getenv("WATCHLIST_TIER", "micro").split(",")
WATCHLIST_MIN_PASSES = int(os.getenv("WATCHLIST_MIN_PASSES", "3"))
WATCHLIST_MAX_SIZE   = int(os.getenv("WATCHLIST_MAX_SIZE",   "20"))
WATCHLIST_FILE       = REPO_ROOT / os.getenv("WATCHLIST_FILE", "watchlist.json")


# ---------------------------------------------------------------------------
# Core functions (module-level so tests can monkeypatch)
# ---------------------------------------------------------------------------

def run_screen() -> list[dict]:
    """Run the microcap screener. Returns results sorted by composite_score desc."""
    from fundamental_testing.microcap_screener import run_microcap_screener
    return run_microcap_screener(
        tier=WATCHLIST_TIER,
        verbose=False,
    )


def load_existing() -> list[str]:
    """Return the current watchlist tickers, or [] if the file is missing/corrupt."""
    if not WATCHLIST_FILE.exists():
        return []
    try:
        return json.loads(WATCHLIST_FILE.read_text())
    except (json.JSONDecodeError, OSError) as exc:
        log.warning("Could not read existing watchlist (%s) — treating as empty.", exc)
        return []


def classify_diff(old: list[str], new: list[str], passes_set: set[str]) -> None:
    """Log added/removed tickers with removal classification."""
    old_set = set(old)
    new_set = set(new)
    added   = sorted(new_set - old_set)
    removed = sorted(old_set - new_set)

    if added:
        log.info("  Added   (%d): %s", len(added), ", ".join(added))
    for ticker in removed:
        reason = "crowded_out" if ticker in passes_set else "failed_gate"
        log.info("  Removed [%s]: %s", reason, ticker)
    if not added and not removed:
        log.info("  No change — watchlist is identical to previous")


def atomic_write(tickers: list[str]) -> None:
    """Write tickers to WATCHLIST_FILE atomically (temp-file + rename)."""
    parent = WATCHLIST_FILE.parent
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", dir=parent, delete=False, suffix=".tmp"
    ) as f:
        json.dump(tickers, f, indent=2)
        tmp_path = f.name
    os.replace(tmp_path, WATCHLIST_FILE)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main() -> int:
    log.info(
        "Starting watchlist update  tier=%s  min_passes=%d  max_size=%d",
        WATCHLIST_TIER, WATCHLIST_MIN_PASSES, WATCHLIST_MAX_SIZE,
    )

    try:
        results = run_screen()
    except Exception as exc:
        log.error("Screener failed: %s", exc)
        return 1

    passes     = [r for r in results if r.get("passed_screen")]
    passes_set = {r["ticker"] for r in passes}
    new_list   = [r["ticker"] for r in passes[:WATCHLIST_MAX_SIZE]]

    log.info("Screened %d tickers — %d passed all four criteria", len(results), len(passes))

    existing   = load_existing()
    cold_start = not WATCHLIST_FILE.exists()

    # ── Keep-previous path ────────────────────────────────────────────────────
    if len(passes) < WATCHLIST_MIN_PASSES and not cold_start:
        log.warning(
            "Pass count %d < MIN_PASSES_TO_UPDATE %d — keeping existing watchlist "
            "(%d tickers). Watchlist is intentionally stale.",
            len(passes), WATCHLIST_MIN_PASSES, len(existing),
        )
        return 0

    # ── Write path (including cold-start) ─────────────────────────────────────
    if cold_start and len(passes) < WATCHLIST_MIN_PASSES:
        log.info(
            "Cold start — MIN_PASSES_TO_UPDATE waived, writing %d ticker(s).",
            len(new_list),
        )
    else:
        log.info("Updating watchlist: %d → %d tickers", len(existing), len(new_list))

    classify_diff(existing, new_list, passes_set)

    try:
        atomic_write(new_list)
    except OSError as exc:
        log.error("Failed to write watchlist.json: %s", exc)
        return 1

    log.info("watchlist.json written: %s", new_list)
    return 0


if __name__ == "__main__":
    sys.exit(main())
