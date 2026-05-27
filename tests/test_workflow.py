"""
Tests for the workflow path: mode-aware config selection and deploy validation.

These are pure-Python unit tests — no IBKR connection required.
"""
import importlib
import json
import os
import sys
import tempfile

import pytest

# Make sure scripts/ is importable
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
from validate_params import validate


# ── validate_params ───────────────────────────────────────────────────────────

def _write_params(path: str, sharpe: float) -> None:
    with open(path, "w") as f:
        json.dump({"sharpe": sharpe, "weights": [], "n": 2.0,
                   "stop_loss": 0.04, "take_profit": 0.08}, f)


def test_validate_accepts_above_threshold(tmp_path):
    p = str(tmp_path / "params.json")
    _write_params(p, sharpe=0.8)
    ok, sharpe = validate(p, min_sharpe=0.5)
    assert ok is True
    assert abs(sharpe - 0.8) < 1e-6


def test_validate_rejects_below_threshold(tmp_path):
    p = str(tmp_path / "params.json")
    _write_params(p, sharpe=0.3)
    ok, sharpe = validate(p, min_sharpe=0.5)
    assert ok is False
    assert abs(sharpe - 0.3) < 1e-6


def test_validate_accepts_at_exact_threshold(tmp_path):
    p = str(tmp_path / "params.json")
    _write_params(p, sharpe=0.5)
    ok, sharpe = validate(p, min_sharpe=0.5)
    assert ok is True


def test_validate_missing_sharpe_key_treated_as_zero(tmp_path):
    p = str(tmp_path / "params.json")
    with open(p, "w") as f:
        json.dump({"weights": [], "n": 2.0}, f)
    ok, sharpe = validate(p, min_sharpe=0.5)
    assert ok is False
    assert sharpe == 0.0


def test_deploy_does_not_overwrite_live_when_rejected(tmp_path):
    """Simulate what run.sh deploy_params does: candidate fails → live unchanged."""
    candidate = str(tmp_path / "latest.candidate.json")
    live      = str(tmp_path / "latest.json")

    _write_params(candidate, sharpe=0.2)  # below gate
    _write_params(live,      sharpe=0.9)  # good existing live params

    ok, _ = validate(candidate, min_sharpe=0.5)
    if ok:
        # Would overwrite — but it shouldn't here
        import shutil
        shutil.copy(candidate, live)

    # Live file must be unchanged
    with open(live) as f:
        live_data = json.load(f)
    assert abs(live_data["sharpe"] - 0.9) < 1e-6


def test_deploy_overwrites_live_when_accepted(tmp_path):
    """Candidate passes gate → live file updated."""
    candidate = str(tmp_path / "latest.candidate.json")
    live      = str(tmp_path / "latest.json")

    _write_params(candidate, sharpe=0.7)
    _write_params(live,      sharpe=0.4)

    ok, _ = validate(candidate, min_sharpe=0.5)
    assert ok is True

    import shutil
    shutil.copy(candidate, live)

    with open(live) as f:
        live_data = json.load(f)
    assert abs(live_data["sharpe"] - 0.7) < 1e-6


# ── config: mode-aware env selection ─────────────────────────────────────────

def _reload_config(env_overrides: dict):
    """Reload app.config with a patched environment, return the module."""
    for k, v in env_overrides.items():
        os.environ[k] = v
    import app.config as cfg
    importlib.reload(cfg)
    return cfg


def _cleanup_env(*keys):
    for k in keys:
        os.environ.pop(k, None)


def test_stock_mode_loads_stock_params(tmp_path):
    try:
        cfg = _reload_config({
            "TRADING_MODE": "stock",
            "PARAMS_FILE": "params/latest.json",
            "TICKER": "AAPL",
        })
        assert cfg.TRADING_MODE == "stock"
        assert cfg.PARAMS_FILE  == "params/latest.json"
        assert cfg.TICKER       == "AAPL"
    finally:
        _cleanup_env("TRADING_MODE", "PARAMS_FILE", "TICKER")


def test_crypto_mode_loads_crypto_params(tmp_path):
    try:
        cfg = _reload_config({
            "TRADING_MODE": "crypto",
            "PARAMS_FILE": "params/crypto_latest.json",
            "TICKER": "BTC",
        })
        assert cfg.TRADING_MODE == "crypto"
        assert cfg.PARAMS_FILE  == "params/crypto_latest.json"
        assert cfg.TICKER       == "BTC"
    finally:
        _cleanup_env("TRADING_MODE", "PARAMS_FILE", "TICKER")


def test_paper_port_sets_account_type_paper():
    try:
        cfg = _reload_config({"IB_PORT": "4002"})
        assert cfg.IS_PAPER     is True
        assert cfg.ACCOUNT_TYPE == "paper"
    finally:
        _cleanup_env("IB_PORT")


def test_live_port_sets_account_type_live():
    try:
        cfg = _reload_config({"IB_PORT": "4001"})
        assert cfg.IS_PAPER     is False
        assert cfg.ACCOUNT_TYPE == "live"
    finally:
        _cleanup_env("IB_PORT")
