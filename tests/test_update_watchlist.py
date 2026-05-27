"""
tests/test_update_watchlist.py

Unit tests for scripts/update_watchlist.py — all tests use monkeypatching,
no network calls or file system side-effects outside of tmp_path.
"""
import json
import logging
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

# Make scripts/ importable
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))

import update_watchlist as uw


@pytest.fixture(autouse=True)
def capture_info(caplog):
    """Capture INFO-level logs from the module under test for all tests."""
    with caplog.at_level(logging.INFO, logger="update_watchlist"):
        yield


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_result(ticker: str, score: float, passed: bool) -> dict:
    return {"ticker": ticker, "composite_score": score, "passed_screen": passed}


def _make_near_pass(ticker: str, score: float, missing: str) -> dict:
    """Create a 3-of-4 near-pass result with exactly one criterion flag False."""
    flag_map = {
        "clustered_insider": "flag_clustered",
        "nav_discount":      "flag_nav_discount",
        "solvency":          "flag_solvent",
        "credit_proxy":      "flag_low_rating",
    }
    result = {
        "ticker":            ticker,
        "composite_score":   score,
        "passed_screen":     False,
        "flag_clustered":    True,
        "flag_nav_discount": True,
        "flag_solvent":      True,
        "flag_low_rating":   True,
        "insider_count":     1,
        "price_to_book":     0.5,
        "altman_z":          1.5,
        "credit_zone":       "distress",
    }
    result[flag_map[missing]] = False
    return result


def _set_watchlist_file(tmp_path: Path) -> Path:
    wf = tmp_path / "watchlist.json"
    uw.WATCHLIST_FILE = wf
    return wf


def _set_research_file(tmp_path: Path) -> Path:
    rf = tmp_path / "research_watchlist.json"
    uw.RESEARCH_WATCHLIST_FILE = rf
    return rf


# ---------------------------------------------------------------------------
# load_existing
# ---------------------------------------------------------------------------

class TestLoadExisting:
    def test_missing_file_returns_empty(self, tmp_path):
        _set_watchlist_file(tmp_path)
        assert uw.load_existing() == []

    def test_valid_file_returns_tickers(self, tmp_path):
        wf = _set_watchlist_file(tmp_path)
        wf.write_text(json.dumps(["AAPL", "MSFT"]))
        assert uw.load_existing() == ["AAPL", "MSFT"]

    def test_corrupt_json_returns_empty(self, tmp_path, caplog):
        wf = _set_watchlist_file(tmp_path)
        wf.write_text("{not valid json")
        result = uw.load_existing()
        assert result == []
        assert "Could not read" in caplog.text


# ---------------------------------------------------------------------------
# classify_diff
# ---------------------------------------------------------------------------

class TestClassifyDiff:
    def test_added_tickers_logged(self, caplog):
        uw.classify_diff(["AAPL"], ["AAPL", "MSFT"], {"AAPL", "MSFT"})
        assert "Added" in caplog.text
        assert "MSFT" in caplog.text

    def test_failed_gate_removal_logged(self, caplog):
        uw.classify_diff(["AAPL", "NVDA"], ["AAPL"], {"AAPL"})
        assert "failed_gate" in caplog.text
        assert "NVDA" in caplog.text

    def test_crowded_out_removal_logged(self, caplog):
        # NVDA passed the screen but didn't make the cap
        uw.classify_diff(["AAPL", "NVDA"], ["AAPL"], {"AAPL", "NVDA"})
        assert "crowded_out" in caplog.text
        assert "NVDA" in caplog.text

    def test_no_change_logged(self, caplog):
        uw.classify_diff(["AAPL"], ["AAPL"], {"AAPL"})
        assert "No change" in caplog.text


# ---------------------------------------------------------------------------
# atomic_write
# ---------------------------------------------------------------------------

class TestAtomicWrite:
    def test_writes_json_array(self, tmp_path):
        _set_watchlist_file(tmp_path)
        uw.atomic_write(["AAPL", "MSFT"])
        assert json.loads(uw.WATCHLIST_FILE.read_text()) == ["AAPL", "MSFT"]

    def test_creates_parent_dirs(self, tmp_path):
        deep = tmp_path / "a" / "b" / "watchlist.json"
        uw.WATCHLIST_FILE = deep
        uw.atomic_write(["NVDA"])
        assert deep.exists()

    def test_overwrites_existing_file(self, tmp_path):
        wf = _set_watchlist_file(tmp_path)
        wf.write_text(json.dumps(["OLD"]))
        uw.atomic_write(["NEW"])
        assert json.loads(wf.read_text()) == ["NEW"]

    def test_no_tmp_file_left_behind(self, tmp_path):
        _set_watchlist_file(tmp_path)
        uw.atomic_write(["AAPL"])
        tmps = list(tmp_path.glob("*.tmp"))
        assert tmps == []


# ---------------------------------------------------------------------------
# build_research_candidates
# ---------------------------------------------------------------------------

class TestBuildResearchCandidates:
    def test_extracts_three_of_four_near_pass(self):
        results = [_make_near_pass("CNXC", 2.25, "clustered_insider")]
        entries = uw.build_research_candidates(results, "2026-01-01T00:00:00")
        assert len(entries) == 1
        e = entries[0]
        assert e["ticker"] == "CNXC"
        assert e["missing_criterion"] == "clustered_insider"
        assert e["composite_score"] == 2.25
        assert e["screened_at"] == "2026-01-01T00:00:00"

    def test_skips_full_passes(self):
        results = [_make_result("PASS", 3.0, True)]
        assert uw.build_research_candidates(results, "ts") == []

    def test_skips_two_of_four(self):
        r = _make_near_pass("TWO", 1.0, "clustered_insider")
        r["flag_nav_discount"] = False  # now two flags are False
        assert uw.build_research_candidates([r], "ts") == []

    def test_skips_error_entries(self):
        r = {"ticker": "ERR", "composite_score": -999.0, "passed_screen": False}
        assert uw.build_research_candidates([r], "ts") == []

    def test_all_four_missing_criteria_recognised(self):
        criteria = ["clustered_insider", "nav_discount", "solvency", "credit_proxy"]
        results  = [_make_near_pass(f"T{i}", float(i), c) for i, c in enumerate(criteria)]
        entries  = uw.build_research_candidates(results, "ts")
        found = {e["missing_criterion"] for e in entries}
        assert found == set(criteria)

    def test_flag_fields_in_entry(self):
        r = _make_near_pass("X", 1.0, "clustered_insider")
        entries = uw.build_research_candidates([r], "ts")
        e = entries[0]
        assert e["flag_nav_discount"] is True
        assert e["flag_solvent"] is True
        assert e["flag_low_rating"] is True


# ---------------------------------------------------------------------------
# load_research_existing
# ---------------------------------------------------------------------------

class TestLoadResearchExisting:
    def test_missing_returns_empty_dict(self, tmp_path):
        _set_research_file(tmp_path)
        assert uw.load_research_existing() == {}

    def test_groups_by_missing_criterion(self, tmp_path):
        rf = _set_research_file(tmp_path)
        data = [
            {"ticker": "A", "missing_criterion": "clustered_insider"},
            {"ticker": "B", "missing_criterion": "nav_discount"},
            {"ticker": "C", "missing_criterion": "clustered_insider"},
        ]
        rf.write_text(json.dumps(data))
        grouped = uw.load_research_existing()
        assert len(grouped["clustered_insider"]) == 2
        assert len(grouped["nav_discount"]) == 1

    def test_corrupt_json_returns_empty(self, tmp_path, caplog):
        rf = _set_research_file(tmp_path)
        rf.write_text("{bad json")
        assert uw.load_research_existing() == {}
        assert "Could not read" in caplog.text


# ---------------------------------------------------------------------------
# update_research_watchlist
# ---------------------------------------------------------------------------

class TestUpdateResearchWatchlist:
    def _run_research(self, tmp_path, results, existing=None, min_passes=3, max_size=20):
        rf = _set_research_file(tmp_path)
        if existing is not None:
            rf.write_text(json.dumps(existing))
        uw.RESEARCH_MIN_PASSES = min_passes
        uw.RESEARCH_MAX_SIZE   = max_size
        uw.update_research_watchlist(results)
        return json.loads(rf.read_text())

    # ── cold start ────────────────────────────────────────────────────────────

    def test_cold_start_writes_all_buckets_regardless_of_count(self, tmp_path, caplog):
        results = [_make_near_pass("A", 1.0, "clustered_insider")]
        written = self._run_research(tmp_path, results, min_passes=5)
        assert len(written) == 1
        assert written[0]["ticker"] == "A"
        assert "Cold start" in caplog.text

    def test_cold_start_empty_results_writes_empty_array(self, tmp_path):
        written = self._run_research(tmp_path, [])
        assert written == []

    # ── per-bucket replacement ────────────────────────────────────────────────

    def test_bucket_above_threshold_replaces(self, tmp_path, caplog):
        old = [{"ticker": "OLD", "missing_criterion": "clustered_insider",
                "composite_score": 0.5, "screened_at": "2025-01-01T00:00:00",
                "insider_count": 0, "flag_nav_discount": True, "flag_solvent": True,
                "flag_low_rating": True, "price_to_book": None, "altman_z": None,
                "credit_zone": None}]
        fresh = [
            _make_near_pass("NEW1", 3.0, "clustered_insider"),
            _make_near_pass("NEW2", 2.0, "clustered_insider"),
            _make_near_pass("NEW3", 1.0, "clustered_insider"),
        ]
        written = self._run_research(tmp_path, fresh, existing=old, min_passes=3)
        tickers = [e["ticker"] for e in written]
        assert "OLD" not in tickers
        assert set(tickers) == {"NEW1", "NEW2", "NEW3"}
        assert "Updating bucket" in caplog.text

    # ── per-bucket keep-previous ──────────────────────────────────────────────

    def test_bucket_below_threshold_keeps_previous(self, tmp_path, caplog):
        old = [{"ticker": "KEEP", "missing_criterion": "nav_discount",
                "composite_score": 1.0, "screened_at": "2025-01-01T00:00:00",
                "insider_count": 2, "flag_nav_discount": False, "flag_solvent": True,
                "flag_low_rating": True, "price_to_book": 0.4, "altman_z": 1.2,
                "credit_zone": "distress"}]
        # Only 1 near-pass for nav_discount — below min_passes=3
        fresh = [_make_near_pass("NEW", 2.0, "nav_discount")]
        written = self._run_research(tmp_path, fresh, existing=old, min_passes=3)
        tickers = [e["ticker"] for e in written]
        assert "KEEP" in tickers
        assert "NEW" not in tickers
        assert "keeping" in caplog.text.lower()

    # ── merge across multiple criteria ────────────────────────────────────────

    def test_merge_replaces_one_bucket_keeps_another(self, tmp_path):
        old = [
            {"ticker": "KEEP", "missing_criterion": "nav_discount",
             "composite_score": 1.0, "screened_at": "2025-01-01T00:00:00",
             "insider_count": 2, "flag_nav_discount": False, "flag_solvent": True,
             "flag_low_rating": True, "price_to_book": 0.4, "altman_z": 1.2,
             "credit_zone": "distress"},
        ]
        # clustered_insider bucket has 3 passes (>= threshold) → replaces
        # nav_discount bucket has 1 pass (< threshold) → keeps old
        fresh = [
            _make_near_pass("CI1", 3.0, "clustered_insider"),
            _make_near_pass("CI2", 2.0, "clustered_insider"),
            _make_near_pass("CI3", 1.0, "clustered_insider"),
            _make_near_pass("ND1", 0.5, "nav_discount"),
        ]
        written = self._run_research(tmp_path, fresh, existing=old, min_passes=3)
        tickers = [e["ticker"] for e in written]
        assert set(tickers) == {"CI1", "CI2", "CI3", "KEEP"}

    # ── flat-array sorting ────────────────────────────────────────────────────

    def test_sorted_by_criterion_then_score_desc(self, tmp_path):
        results = [
            _make_near_pass("ND_LOW",  1.0, "nav_discount"),
            _make_near_pass("ND_HIGH", 3.0, "nav_discount"),
            _make_near_pass("CI_MID",  2.0, "clustered_insider"),
        ]
        written = self._run_research(tmp_path, results, min_passes=1)
        criteria = [e["missing_criterion"] for e in written]
        # clustered_insider < nav_discount alphabetically
        assert criteria == ["clustered_insider", "nav_discount", "nav_discount"]
        nav_scores = [e["composite_score"] for e in written if e["missing_criterion"] == "nav_discount"]
        assert nav_scores == sorted(nav_scores, reverse=True)

    # ── max_size cap ──────────────────────────────────────────────────────────

    def test_max_size_caps_per_bucket(self, tmp_path):
        results = [_make_near_pass(f"T{i}", float(i), "clustered_insider") for i in range(5)]
        written = self._run_research(tmp_path, results, min_passes=1, max_size=3)
        assert len(written) == 3

    # ── new bucket without previous ───────────────────────────────────────────

    def test_new_bucket_writes_even_below_threshold(self, tmp_path, caplog):
        old = [{"ticker": "KEEP", "missing_criterion": "nav_discount",
                "composite_score": 1.0, "screened_at": "2025-01-01T00:00:00",
                "insider_count": 0, "flag_nav_discount": False, "flag_solvent": True,
                "flag_low_rating": True, "price_to_book": 0.4, "altman_z": 1.2,
                "credit_zone": "distress"}]
        # solvency bucket is new — no previous entry for it
        fresh = [_make_near_pass("NEW", 1.0, "solvency")]
        written = self._run_research(tmp_path, fresh, existing=old, min_passes=3)
        tickers = [e["ticker"] for e in written]
        assert "NEW" in tickers
        assert "New bucket" in caplog.text


# ---------------------------------------------------------------------------
# diff_research_watchlist
# ---------------------------------------------------------------------------

def _research_entry(ticker: str, crit: str, score: float, insiders: int = 0) -> dict:
    return {
        "ticker": ticker, "missing_criterion": crit,
        "composite_score": score, "insider_count": insiders,
    }


class TestDiffResearch:
    def _diff(self, prev, curr, full_passes=None, caplog=None):
        uw.diff_research_watchlist(prev, curr, set(full_passes or []))

    def test_no_changes_logs_no_changes(self, caplog):
        e = _research_entry("A", "clustered_insider", 2.0, insiders=1)
        self._diff([e], [e])
        assert "no changes" in caplog.text

    def test_new_entrant_logged(self, caplog):
        prev = []
        curr = [_research_entry("NEW", "clustered_insider", 2.0, insiders=1)]
        self._diff(prev, curr)
        assert "+ NEW" in caplog.text

    def test_dropped_name_logged(self, caplog):
        prev = [_research_entry("OLD", "nav_discount", 1.5)]
        self._diff(prev, [])
        assert "- OLD" in caplog.text

    def test_promoted_to_full_pass_logged(self, caplog):
        prev = [_research_entry("PRGO", "clustered_insider", 4.0, insiders=2)]
        self._diff(prev, [], full_passes={"PRGO"})
        assert "↑ PRGO" in caplog.text
        assert "promoted" in caplog.text.lower()

    def test_promoted_not_in_dropped(self, caplog):
        prev = [_research_entry("PRGO", "clustered_insider", 4.0, insiders=2)]
        self._diff(prev, [], full_passes={"PRGO"})
        assert "- PRGO" not in caplog.text

    def test_insider_count_change_logged(self, caplog):
        prev = [_research_entry("CNXC", "clustered_insider", 3.0, insiders=1)]
        curr = [_research_entry("CNXC", "clustered_insider", 3.0, insiders=2)]
        self._diff(prev, curr)
        assert "~ CNXC" in caplog.text
        assert "1→2" in caplog.text

    def test_approaching_full_pass_flagged(self, caplog):
        prev = [_research_entry("CNXC", "clustered_insider", 3.0, insiders=1)]
        curr = [_research_entry("CNXC", "clustered_insider", 3.0, insiders=2)]
        self._diff(prev, curr)
        assert "FULL PASS" in caplog.text

    def test_non_clustered_bucket_no_full_pass_flag(self, caplog):
        prev = [_research_entry("X", "nav_discount", 2.0, insiders=1)]
        curr = [_research_entry("X", "nav_discount", 2.0, insiders=2)]
        self._diff(prev, curr)
        assert "FULL PASS" not in caplog.text

    def test_multi_bucket_changes_logged_separately(self, caplog):
        prev = [
            _research_entry("A", "clustered_insider", 2.0),
            _research_entry("B", "nav_discount", 1.5),
        ]
        curr = [
            _research_entry("A2", "clustered_insider", 2.0),
            _research_entry("B2", "nav_discount", 1.5),
        ]
        self._diff(prev, curr)
        assert "research diff [clustered_insider]" in caplog.text
        assert "research diff [nav_discount]" in caplog.text

    def test_empty_prev_logs_all_as_added(self, caplog):
        curr = [
            _research_entry("X", "solvency", 1.0),
            _research_entry("Y", "solvency", 0.5),
        ]
        self._diff([], curr)
        assert "+ X" in caplog.text
        assert "+ Y" in caplog.text


# ---------------------------------------------------------------------------
# main() — strict gate with keep-previous (production)
# ---------------------------------------------------------------------------

class TestMain:
    def _run(self, tmp_path, results, existing=None, min_passes=3, max_size=20):
        """Helper: run main() with patched screener and both file paths."""
        wf = _set_watchlist_file(tmp_path)
        _set_research_file(tmp_path)
        if existing is not None:
            wf.write_text(json.dumps(existing))
        uw.WATCHLIST_MIN_PASSES = min_passes
        uw.WATCHLIST_MAX_SIZE   = max_size
        uw.RESEARCH_MIN_PASSES  = min_passes
        with patch.object(uw, "run_screen", return_value=results):
            return uw.main()

    # ── happy path ────────────────────────────────────────────────────────────

    def test_writes_watchlist_when_enough_passes(self, tmp_path):
        results = [_make_result(t, float(i), True) for i, t in enumerate(["A", "B", "C"])]
        rc = self._run(tmp_path, results)
        assert rc == 0
        written = json.loads(uw.WATCHLIST_FILE.read_text())
        assert written == ["A", "B", "C"]

    def test_only_passed_tickers_written(self, tmp_path):
        results = [
            _make_result("PASS1", 3.0, True),
            _make_result("FAIL1", 2.0, False),
            _make_result("PASS2", 1.0, True),
            _make_result("PASS3", 0.5, True),
        ]
        self._run(tmp_path, results)
        written = json.loads(uw.WATCHLIST_FILE.read_text())
        assert "FAIL1" not in written
        assert set(written) == {"PASS1", "PASS2", "PASS3"}

    def test_max_size_caps_output(self, tmp_path):
        results = [_make_result(t, float(i), True) for i, t in enumerate(["A", "B", "C", "D"])]
        rc = self._run(tmp_path, results, max_size=2)
        assert rc == 0
        written = json.loads(uw.WATCHLIST_FILE.read_text())
        assert len(written) == 2

    # ── keep-previous path ────────────────────────────────────────────────────

    def test_keeps_previous_when_below_min_passes(self, tmp_path, caplog):
        existing = ["OLD1", "OLD2", "OLD3"]
        results = [_make_result("NEW", 1.0, True), _make_result("NEW2", 0.5, True)]
        rc = self._run(tmp_path, results, existing=existing)
        assert rc == 0
        written = json.loads(uw.WATCHLIST_FILE.read_text())
        assert written == existing
        assert "keeping existing" in caplog.text.lower()

    def test_keep_previous_does_not_overwrite(self, tmp_path):
        existing = ["KEEP1", "KEEP2", "KEEP3"]
        rc = self._run(tmp_path, [], existing=existing)
        assert rc == 0
        assert json.loads(uw.WATCHLIST_FILE.read_text()) == existing

    # ── cold-start path ───────────────────────────────────────────────────────

    def test_cold_start_writes_even_below_min_passes(self, tmp_path, caplog):
        results = [_make_result("LONE", 1.0, True)]
        rc = self._run(tmp_path, results)
        assert rc == 0
        written = json.loads(uw.WATCHLIST_FILE.read_text())
        assert written == ["LONE"]
        assert "cold start" in caplog.text.lower()

    def test_cold_start_with_zero_passes_writes_empty(self, tmp_path):
        rc = self._run(tmp_path, [])
        assert rc == 0
        assert json.loads(uw.WATCHLIST_FILE.read_text()) == []

    # ── screener failure ──────────────────────────────────────────────────────

    def test_screener_crash_returns_exit_1(self, tmp_path):
        _set_watchlist_file(tmp_path)
        _set_research_file(tmp_path)
        with patch.object(uw, "run_screen", side_effect=RuntimeError("API down")):
            rc = uw.main()
        assert rc == 1

    # ── diff classification ───────────────────────────────────────────────────

    def test_diff_logs_failed_gate_on_update(self, tmp_path, caplog):
        existing = ["OLD"]
        results = [_make_result("NEW1", 3.0, True),
                   _make_result("NEW2", 2.0, True),
                   _make_result("NEW3", 1.0, True)]
        self._run(tmp_path, results, existing=existing)
        assert "failed_gate" in caplog.text

    def test_diff_logs_crowded_out_on_cap(self, tmp_path, caplog):
        existing = ["A", "B", "C"]
        results = [_make_result(t, float(i), True) for i, t in enumerate(["A", "B", "C"])]
        self._run(tmp_path, results, existing=existing, max_size=2)
        assert "crowded_out" in caplog.text

    # ── dual-output run behavior ──────────────────────────────────────────────

    def test_dual_output_produces_both_files(self, tmp_path):
        full_pass = _make_result("FULL", 4.0, True)
        full_pass.update({
            "flag_clustered": True, "flag_nav_discount": True,
            "flag_solvent": True, "flag_low_rating": True,
            "insider_count": 5, "price_to_book": 0.6,
            "altman_z": 1.5, "credit_zone": "distress",
        })
        near_pass = _make_near_pass("NEAR", 2.5, "clustered_insider")
        # Need 3+ full passes for production update
        results = [
            _make_result("A", 3.0, True), _make_result("B", 2.0, True),
            _make_result("C", 1.0, True), near_pass,
        ]
        rc = self._run(tmp_path, results, min_passes=3)
        assert rc == 0
        assert uw.WATCHLIST_FILE.exists()
        assert uw.RESEARCH_WATCHLIST_FILE.exists()

    def test_research_written_even_on_production_keep_previous(self, tmp_path):
        """Research file is updated even when production keeps previous."""
        existing = ["OLD1", "OLD2", "OLD3"]
        near_pass = _make_near_pass("NP", 2.0, "clustered_insider")
        # Only 1 full pass → production keep-previous; but near_pass is a research candidate
        results = [_make_result("ONE", 1.0, True), near_pass]
        self._run(tmp_path, results, existing=existing, min_passes=3)
        # Production file unchanged
        assert json.loads(uw.WATCHLIST_FILE.read_text()) == existing
        # Research file written
        assert uw.RESEARCH_WATCHLIST_FILE.exists()

    # ── production log prefix ─────────────────────────────────────────────────

    def test_production_update_log_has_prefix(self, tmp_path, caplog):
        results = [_make_result(t, float(i), True) for i, t in enumerate(["A", "B", "C"])]
        self._run(tmp_path, results)
        assert "production:" in caplog.text

    def test_research_log_has_bucket_prefix(self, tmp_path, caplog):
        near_pass = _make_near_pass("NP", 2.0, "clustered_insider")
        results = [_make_result(t, float(i), True) for i, t in enumerate(["A", "B", "C"])]
        results.append(near_pass)
        self._run(tmp_path, results)
        assert "research [clustered_insider]" in caplog.text

    # ── research write failure → exit 1 ──────────────────────────────────────

    def test_research_write_failure_returns_exit_1(self, tmp_path):
        results = [_make_result(t, float(i), True) for i, t in enumerate(["A", "B", "C"])]
        _set_watchlist_file(tmp_path)
        _set_research_file(tmp_path)
        uw.WATCHLIST_MIN_PASSES = 3
        uw.WATCHLIST_MAX_SIZE   = 20
        with patch.object(uw, "run_screen", return_value=results):
            with patch.object(uw, "update_research_watchlist",
                              side_effect=OSError("disk full")):
                rc = uw.main()
        assert rc == 1
