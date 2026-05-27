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


def _set_watchlist_file(tmp_path: Path) -> Path:
    wf = tmp_path / "watchlist.json"
    # Point the module at the tmp file for each test
    uw.WATCHLIST_FILE = wf
    return wf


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
# main() — strict gate with keep-previous
# ---------------------------------------------------------------------------

class TestMain:
    def _run(self, tmp_path, results, existing=None, min_passes=3, max_size=20):
        """Helper: run main() with patched screener and watchlist path."""
        wf = _set_watchlist_file(tmp_path)
        if existing is not None:
            wf.write_text(json.dumps(existing))
        uw.WATCHLIST_MIN_PASSES = min_passes
        uw.WATCHLIST_MAX_SIZE   = max_size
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
        # Zero passes — well below min
        rc = self._run(tmp_path, [], existing=existing)
        assert rc == 0
        assert json.loads(uw.WATCHLIST_FILE.read_text()) == existing

    # ── cold-start path ───────────────────────────────────────────────────────

    def test_cold_start_writes_even_below_min_passes(self, tmp_path, caplog):
        # No watchlist.json exists, only 1 pass → still writes
        results = [_make_result("LONE", 1.0, True)]
        rc = self._run(tmp_path, results)   # no existing= means cold start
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
