# Research Watchlist Design

## Goal

Extend the existing watchlist update flow to generate a second artifact,
`research_watchlist.json`, alongside `watchlist.json`.

The production watchlist remains strict: only full-pass names update
`watchlist.json`.

The research watchlist captures 3-of-4 near-pass buckets as a richer,
actionable artifact for follow-up research without changing production
trading behavior.

## Scope

This design covers:

- extending `scripts/update_watchlist.py`
- preserving `run.sh --update-watchlist` as the single entry point
- defining the file format and update policy for `research_watchlist.json`
- configuration, logging, and scheduling expectations

This design does not change:

- the production gate for `watchlist.json`
- trading behavior
- options screener behavior

## Artifacts

### Production watchlist

`watchlist.json` remains a flat ticker list and keeps the current strict-gate
policy:

- eligible tickers must have `passed_screen=True`
- if passes are below `WATCHLIST_MIN_PASSES`, keep the previous file
- cold start writes whatever passes exist if the file is missing

### Research watchlist

`research_watchlist.json` is a flat JSON array of objects with per-ticker
metadata:

```json
[
  {
    "ticker": "CNXC",
    "composite_score": 2.25,
    "missing_criterion": "clustered_insider",
    "insider_count": 1,
    "flag_nav_discount": true,
    "flag_solvent": true,
    "flag_low_rating": true,
    "price_to_book": 0.58,
    "altman_z": 0.42,
    "credit_zone": "distress",
    "screened_at": "2026-05-27T10:48:15"
  }
]
```

`missing_criterion` is a single string because the research file is for
3-of-4 buckets where exactly one criterion is missing.

The file is generalized from the start and may contain multiple buckets such
as:

- `clustered_insider`
- `nav_discount`
- `solvency`
- `credit_proxy`

`missing_criterion` uses the screener's native criterion key names rather than
derived labels. This keeps the research file aligned with the screener output
and backtest code and avoids a separate mapping layer.

## Update Policy

### Production file

Production behavior stays unchanged.

### Research file

The research file uses per-bucket keep-previous behavior.

For each `missing_criterion` bucket independently:

- if the bucket has at least `RESEARCH_MIN_PASSES`, replace that bucket with
  fresh results capped at `RESEARCH_MAX_SIZE`
- if the bucket has fewer than `RESEARCH_MIN_PASSES`, keep the previous bucket
  unchanged
- if `research_watchlist.json` does not exist yet, write all buckets regardless
  of count, still capped at `RESEARCH_MAX_SIZE` per bucket

Merge behavior:

- start from the previous file grouped by `missing_criterion`
- replace only buckets that cleared the threshold this run
- keep previous buckets for criteria that did not clear the threshold
- flatten back to a single array
- sort by `missing_criterion`, then by `composite_score` descending
- write atomically

This means a thin or empty bucket in one run does not wipe out previous
research candidates for that criterion.

## File Locations

Defaults live at repo root:

- `WATCHLIST_FILE=watchlist.json`
- `RESEARCH_WATCHLIST_FILE=research_watchlist.json`

This keeps both generated artifacts aligned with the existing local file-driven
pattern.

## Configuration

Additive env vars:

- `WATCHLIST_TIER=micro`
- `WATCHLIST_MIN_PASSES=3`
- `WATCHLIST_MAX_SIZE=20`
- `RESEARCH_WATCHLIST_FILE=research_watchlist.json`
- `RESEARCH_MIN_PASSES=3`
- `RESEARCH_MAX_SIZE=20`

The connector must explicitly pass the configured tier into the screener rather
than relying on the screener default.

## Logging

Logging should mirror the production pattern so both outputs are easy to scan
in one log stream.

Examples:

```text
[update_watchlist] INFO  production: Updating watchlist: 5 -> 3 tickers
[update_watchlist] INFO  research [clustered_insider]: Updating bucket: 8 -> 12 tickers
[update_watchlist] WARNING research [nav_discount]: Pass count 1 < MIN_PASSES 3 - keeping 6 tickers
[update_watchlist] INFO  research [credit_proxy]: Cold start - writing 2 ticker(s)
```

The prefix convention is:

- `production:`
- `research [bucket]:`

This allows simple grep-based filtering without a separate log file.

## Run Contract

`run.sh --update-watchlist` remains the single command.

One run should:

- execute the screener once
- update `watchlist.json`
- update `research_watchlist.json`
- log both production and research outcomes

Exit behavior:

- exit `0` when the run completes successfully, including keep-previous paths
- exit non-zero only on technical failure

## Scheduling

Scheduling remains unchanged:

- weekly cron
- Sunday 6:00 AM local server time, before market open
- same `--update-watchlist` command

Example:

```cron
0 6 * * 0 cd /path/to/trading-app && ./run.sh --update-watchlist >> watchlist_update.log 2>&1
```

## Error Handling

The updater should:

- preserve production and research files independently on soft threshold misses
- write atomically when replacing files
- fail loudly on technical errors with non-zero exit status
- avoid partial writes to either artifact

## Testing

Add unit coverage for:

- research file cold start
- per-bucket replacement
- per-bucket keep-previous
- merge behavior across multiple criteria
- flat-array sorting
- dual-output run behavior
- logging for production and research paths
- technical-failure exit behavior

## Rationale

The backtest indicates the main 3-of-4 signal is in near-pass buckets,
especially names missing only insider confirmation. Capturing those names in a
separate research artifact preserves production discipline while making the
observed signal operationally useful.
