#!/usr/bin/env python3
"""
scripts/update_watchlist.py

Run the microcap deep-value screener against the micro-cap universe and
update watchlist.json with the top passing tickers.  Also produces a
second artifact, research_watchlist.json, capturing 3-of-4 near-passes
organised by the single missing criterion.

Production policy (strict gate with keep-previous fallback):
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

Research policy (per-bucket keep-previous):
  - Find tickers where exactly 3-of-4 criteria flags are True (near-passes).
  - For each missing_criterion bucket independently:
      if n >= RESEARCH_MIN_PASSES: replace that bucket (capped at RESEARCH_MAX_SIZE)
      if n < RESEARCH_MIN_PASSES AND previous bucket exists: keep previous
      if no previous bucket: write fresh regardless of count
  - File is missing (cold start): write all buckets regardless of count.
  - Sort the flat output by missing_criterion ASC, composite_score DESC.
  - Write atomically.

Exit codes:
  0 — ran successfully (including keep-previous soft paths)
  1 — technical failure (import error, screener crash, write error)
"""
import json
import logging
import os
import sys
import tempfile
from datetime import datetime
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

RESEARCH_WATCHLIST_FILE = REPO_ROOT / os.getenv("RESEARCH_WATCHLIST_FILE", "research_watchlist.json")
RESEARCH_MIN_PASSES     = int(os.getenv("RESEARCH_MIN_PASSES", "3"))
RESEARCH_MAX_SIZE       = int(os.getenv("RESEARCH_MAX_SIZE",   "20"))

# Screener flag key → missing_criterion name used in the research file.
_CRITERION_MAP = {
    "flag_clustered":    "clustered_insider",
    "flag_nav_discount": "nav_discount",
    "flag_solvent":      "solvency",
    "flag_low_rating":   "credit_proxy",
}


# ---------------------------------------------------------------------------
# Core functions — production watchlist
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
# Core functions — research watchlist
# ---------------------------------------------------------------------------

def build_research_candidates(results: list[dict], screened_at: str) -> list[dict]:
    """Extract 3-of-4 near-passes: exactly one criterion flag False, three True."""
    entries = []
    for r in results:
        if r.get("passed_screen"):
            continue
        # Skip error entries (sentinel composite_score)
        if r.get("composite_score", -999) <= -999:
            continue

        flags = {k: bool(r.get(k, False)) for k in _CRITERION_MAP}
        false_flags = [k for k, v in flags.items() if not v]

        if len(false_flags) != 1:
            continue

        missing_criterion = _CRITERION_MAP[false_flags[0]]

        entries.append({
            "ticker":            r["ticker"],
            "composite_score":   r.get("composite_score", 0.0),
            "missing_criterion": missing_criterion,
            "insider_count":     r.get("insider_count", 0),
            "flag_nav_discount": flags["flag_nav_discount"],
            "flag_solvent":      flags["flag_solvent"],
            "flag_low_rating":   flags["flag_low_rating"],
            "price_to_book":     r.get("price_to_book"),
            "altman_z":          r.get("altman_z"),
            "credit_zone":       r.get("credit_zone"),
            "screened_at":       screened_at,
        })
    return entries


def load_research_existing() -> dict[str, list[dict]]:
    """Load research_watchlist.json grouped by missing_criterion.

    Returns {} if the file is missing or corrupt.
    """
    if not RESEARCH_WATCHLIST_FILE.exists():
        return {}
    try:
        entries = json.loads(RESEARCH_WATCHLIST_FILE.read_text())
        grouped: dict[str, list[dict]] = {}
        for entry in entries:
            crit = entry.get("missing_criterion", "unknown")
            grouped.setdefault(crit, []).append(entry)
        return grouped
    except (json.JSONDecodeError, OSError) as exc:
        log.warning(
            "Could not read existing research watchlist (%s) — treating as empty.", exc
        )
        return {}


def atomic_write_research(entries: list[dict]) -> None:
    """Write entries to RESEARCH_WATCHLIST_FILE atomically."""
    parent = RESEARCH_WATCHLIST_FILE.parent
    parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="w", dir=parent, delete=False, suffix=".tmp"
    ) as f:
        json.dump(entries, f, indent=2)
        tmp_path = f.name
    os.replace(tmp_path, RESEARCH_WATCHLIST_FILE)


def update_research_watchlist(results: list[dict]) -> None:
    """Update research_watchlist.json using per-bucket keep-previous logic."""
    screened_at = datetime.now().isoformat(timespec="seconds")
    candidates  = build_research_candidates(results, screened_at)

    fresh: dict[str, list[dict]] = {}
    for entry in candidates:
        fresh.setdefault(entry["missing_criterion"], []).append(entry)

    previous   = load_research_existing()
    cold_start = not RESEARCH_WATCHLIST_FILE.exists()

    merged: dict[str, list[dict]] = {}
    for crit in sorted(set(fresh) | set(previous)):
        bucket      = fresh.get(crit, [])
        prev_bucket = previous.get(crit, [])
        n           = len(bucket)

        if cold_start or not prev_bucket:
            kept  = bucket[:RESEARCH_MAX_SIZE]
            merged[crit] = kept
            label = "Cold start" if cold_start else "New bucket"
            log.info("research [%s]: %s — writing %d ticker(s)", crit, label, len(kept))
        elif n >= RESEARCH_MIN_PASSES:
            kept  = bucket[:RESEARCH_MAX_SIZE]
            merged[crit] = kept
            log.info(
                "research [%s]: Updating bucket: %d → %d tickers",
                crit, len(prev_bucket), len(kept),
            )
        else:
            merged[crit] = prev_bucket
            log.warning(
                "research [%s]: Pass count %d < MIN_PASSES %d — keeping %d ticker(s)",
                crit, n, RESEARCH_MIN_PASSES, len(prev_bucket),
            )

    flat = []
    for crit in sorted(merged):
        flat.extend(merged[crit])
    flat.sort(key=lambda e: (e["missing_criterion"], -e.get("composite_score", 0.0)))

    atomic_write_research(flat)
    log.info("research_watchlist.json written: %d total entries", len(flat))


# ---------------------------------------------------------------------------
# Research diff — week-over-week change report
# ---------------------------------------------------------------------------

def diff_research_watchlist(
    prev: list[dict],
    curr: list[dict],
    full_passes: set[str],
) -> None:
    """Log week-over-week changes to the research watchlist, per bucket.

    Highlights:
      ↑  name promoted — left research because it now passes all four criteria
      +  new entrant to the bucket this run
      -  dropped from the bucket
      ~  same name, insider_count changed (marked [→ FULL PASS?] when it hits 2
         in the clustered_insider bucket — one insider away from the gate)
    """
    def _group(entries: list[dict]) -> dict[str, dict[str, dict]]:
        out: dict[str, dict[str, dict]] = {}
        for e in entries:
            crit = e.get("missing_criterion", "unknown")
            out.setdefault(crit, {})[e["ticker"]] = e
        return out

    prev_map = _group(prev)
    curr_map = _group(curr)
    any_change = False

    for crit in sorted(set(prev_map) | set(curr_map)):
        p = prev_map.get(crit, {})
        c = curr_map.get(crit, {})

        prev_t = set(p)
        curr_t = set(c)

        added    = sorted(curr_t - prev_t)
        removed  = sorted(prev_t - curr_t)
        promoted = sorted(t for t in removed if t in full_passes)
        dropped  = sorted(t for t in removed if t not in full_passes)

        changed: list[tuple[str, int, int, float]] = []
        for ticker in sorted(prev_t & curr_t):
            old_ins = p[ticker].get("insider_count", 0)
            new_ins = c[ticker].get("insider_count", 0)
            if old_ins != new_ins:
                changed.append((ticker, old_ins, new_ins,
                                 c[ticker].get("composite_score", 0.0)))

        if not added and not dropped and not promoted and not changed:
            continue

        any_change = True
        log.info(
            "research diff [%s]: %d → %d entries  (+%d  -%d%s)",
            crit, len(p), len(c), len(added), len(dropped),
            f"  ↑{len(promoted)} to watchlist" if promoted else "",
        )
        for ticker in promoted:
            score = p[ticker].get("composite_score", 0.0)
            log.info("  research diff [%s]  ↑ %s  score=%.2f — promoted to full-pass watchlist",
                     crit, ticker, score)
        for ticker in added:
            e = c[ticker]
            log.info("  research diff [%s]  + %s  score=%.2f  insiders=%d",
                     crit, ticker, e.get("composite_score", 0.0), e.get("insider_count", 0))
        for ticker in dropped:
            e = p[ticker]
            log.info("  research diff [%s]  - %s  (was score=%.2f  insiders=%d)",
                     crit, ticker, e.get("composite_score", 0.0), e.get("insider_count", 0))
        for ticker, old_ins, new_ins, score in sorted(changed, key=lambda x: -x[3]):
            watch = (
                "  [→ FULL PASS?]"
                if crit == "clustered_insider" and new_ins >= 2
                else ""
            )
            log.info("  research diff [%s]  ~ %s  insiders %d→%d  score=%.2f%s",
                     crit, ticker, old_ins, new_ins, score, watch)

    if not any_change:
        log.info("research diff: no changes from previous run")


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

    existing        = load_existing()
    prod_cold_start = not WATCHLIST_FILE.exists()

    # ── Production watchlist ──────────────────────────────────────────────────
    if len(passes) < WATCHLIST_MIN_PASSES and not prod_cold_start:
        log.warning(
            "production: Pass count %d < MIN_PASSES_TO_UPDATE %d — keeping existing watchlist "
            "(%d tickers). Watchlist is intentionally stale.",
            len(passes), WATCHLIST_MIN_PASSES, len(existing),
        )
    else:
        if prod_cold_start and len(passes) < WATCHLIST_MIN_PASSES:
            log.info(
                "production: Cold start — writing %d ticker(s).", len(new_list)
            )
        else:
            log.info(
                "production: Updating watchlist: %d → %d tickers",
                len(existing), len(new_list),
            )

        classify_diff(existing, new_list, passes_set)

        try:
            atomic_write(new_list)
        except OSError as exc:
            log.error("Failed to write watchlist.json: %s", exc)
            return 1

        log.info("watchlist.json written: %s", new_list)

    # ── Research watchlist ────────────────────────────────────────────────────
    prev_research: list[dict] = []
    if RESEARCH_WATCHLIST_FILE.exists():
        try:
            prev_research = json.loads(RESEARCH_WATCHLIST_FILE.read_text())
        except (json.JSONDecodeError, OSError):
            prev_research = []

    try:
        update_research_watchlist(results)
    except OSError as exc:
        log.error("Failed to write research_watchlist.json: %s", exc)
        return 1

    try:
        curr_research = json.loads(RESEARCH_WATCHLIST_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        curr_research = []

    diff_research_watchlist(prev_research, curr_research, passes_set)

    return 0


if __name__ == "__main__":
    sys.exit(main())
