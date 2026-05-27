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
