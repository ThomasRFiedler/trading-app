from datetime import datetime, timezone, timedelta
import pytest
from screener.state import ScreenerState
from screener.signal import ContractSnapshot
from screener.config import ScreenerConfig


def _cfg(**overrides) -> ScreenerConfig:
    defaults = dict(
        telegram_bot_token="", telegram_chat_id="",
        ib_host="127.0.0.1", ib_port=4002, screener_client_id=2,
        watchlist_file="watchlist.json",
        volume_oi_ratio_threshold=3.0, min_volume=500, min_oi=200,
        min_premium=0.0, max_dte=45, strike_band_pct=0.10,
        max_contracts_per_ticker=30, scan_interval_min=15,
        alert_cooldown_min=60, rearm_scans=3, screener_enabled=True,
    )
    defaults.update(overrides)
    return ScreenerConfig(**defaults)


def _snap(scanned_at=None, **overrides) -> ContractSnapshot:
    defaults = dict(
        ticker="NVAX", expiry="2026-06-20", strike=8.0, right="C",
        open_interest=610, volume=4200, bid=0.45, ask=0.55,
        stock_price=7.84, stock_pct_change=0.012,
        scanned_at=scanned_at or datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc),
    )
    defaults.update(overrides)
    return ContractSnapshot(**defaults)


@pytest.fixture
def state(tmp_path):
    return ScreenerState(str(tmp_path / "test.db"))


def test_schema_created(state):
    with state._conn() as conn:
        tables = {r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()}
    assert {"snapshots", "alert_state", "scan_results"} == tables


def test_record_snapshot_persists_row(state):
    snap = _snap()
    state.record_snapshot(snap)
    with state._conn() as conn:
        row = conn.execute("SELECT ticker, strike, volume FROM snapshots").fetchone()
    assert row == ("NVAX", 8.0, 4200)


def test_record_snapshot_stores_stock_price_and_pct_change(state):
    snap = _snap(stock_price=7.84, stock_pct_change=0.012)
    state.record_snapshot(snap)
    with state._conn() as conn:
        row = conn.execute(
            "SELECT stock_price, stock_pct_change FROM snapshots"
        ).fetchone()
    assert row[0] == pytest.approx(7.84)
    assert row[1] == pytest.approx(0.012)


# ── Alert state: first observation above threshold ────────────────────────────

def test_first_above_threshold_fires_alert(state):
    snap = _snap()
    result = state.evaluate_alert_state(snap, above=True, cfg=_cfg())
    assert result is True


def test_first_above_threshold_inserts_suppressed_row(state):
    snap = _snap()
    state.evaluate_alert_state(snap, above=True, cfg=_cfg())
    with state._conn() as conn:
        row = conn.execute(
            "SELECT armed FROM alert_state WHERE ticker='NVAX'"
        ).fetchone()
    assert row[0] == 0  # suppressed after alert


# ── Alert state: stays above threshold ───────────────────────────────────────

def test_second_above_threshold_does_not_fire(state):
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 5, 26, 14, 15, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=_cfg())
    result = state.evaluate_alert_state(_snap(scanned_at=t1), above=True, cfg=_cfg())
    assert result is False


def test_above_threshold_updates_last_above_threshold_at(state):
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 5, 26, 14, 15, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=_cfg())
    state.evaluate_alert_state(_snap(scanned_at=t1), above=True, cfg=_cfg())
    with state._conn() as conn:
        row = conn.execute(
            "SELECT last_above_threshold_at FROM alert_state WHERE ticker='NVAX'"
        ).fetchone()
    assert t1.isoformat() in row[0]


# ── Alert state: below threshold, re-arm logic ───────────────────────────────

def test_below_threshold_increments_consecutive_below(state):
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 5, 26, 14, 15, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=_cfg())
    state.evaluate_alert_state(_snap(scanned_at=t1), above=False, cfg=_cfg())
    with state._conn() as conn:
        row = conn.execute(
            "SELECT consecutive_below_scans FROM alert_state WHERE ticker='NVAX'"
        ).fetchone()
    assert row[0] == 1


def test_does_not_rearm_until_both_conditions_met(state):
    cfg = _cfg(rearm_scans=3, alert_cooldown_min=60)
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=cfg)
    # 3 consecutive below scans but only 30 min elapsed — cooldown not met
    for i in range(1, 4):
        t = t0 + timedelta(minutes=i * 10)
        state.evaluate_alert_state(_snap(scanned_at=t), above=False, cfg=cfg)
    with state._conn() as conn:
        row = conn.execute(
            "SELECT armed FROM alert_state WHERE ticker='NVAX'"
        ).fetchone()
    assert row[0] == 0  # still suppressed


def test_rearms_when_both_conditions_met(state):
    cfg = _cfg(rearm_scans=3, alert_cooldown_min=60)
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=cfg)
    # 3 consecutive below scans AND 75 min elapsed
    for i in range(1, 4):
        t = t0 + timedelta(minutes=i * 25)
        state.evaluate_alert_state(_snap(scanned_at=t), above=False, cfg=cfg)
    with state._conn() as conn:
        row = conn.execute(
            "SELECT armed FROM alert_state WHERE ticker='NVAX'"
        ).fetchone()
    assert row[0] == 1  # re-armed


def test_noisy_print_resets_consecutive_below_and_cooldown(state):
    cfg = _cfg(rearm_scans=3, alert_cooldown_min=60)
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=cfg)
    # 2 scans below
    state.evaluate_alert_state(_snap(scanned_at=t0 + timedelta(minutes=15)), above=False, cfg=cfg)
    state.evaluate_alert_state(_snap(scanned_at=t0 + timedelta(minutes=30)), above=False, cfg=cfg)
    # Goes above again — resets consecutive_below and advances last_above_threshold_at
    t_spike = t0 + timedelta(minutes=45)
    state.evaluate_alert_state(_snap(scanned_at=t_spike), above=True, cfg=cfg)
    with state._conn() as conn:
        row = conn.execute(
            "SELECT consecutive_below_scans, last_above_threshold_at FROM alert_state WHERE ticker='NVAX'"
        ).fetchone()
    assert row[0] == 0
    assert t_spike.isoformat() in row[1]


def test_rearmed_contract_fires_again_on_next_above(state):
    cfg = _cfg(rearm_scans=3, alert_cooldown_min=60)
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=cfg)
    for i in range(1, 4):
        t = t0 + timedelta(minutes=i * 25)
        state.evaluate_alert_state(_snap(scanned_at=t), above=False, cfg=cfg)
    # Now re-armed; next above should fire
    t_refire = t0 + timedelta(minutes=120)
    result = state.evaluate_alert_state(_snap(scanned_at=t_refire), above=True, cfg=cfg)
    assert result is True


# ── Scan results ──────────────────────────────────────────────────────────────

def test_record_scan_result_success(state):
    state.record_scan_result(success=True, tickers=5, alerts=2)
    status = state.get_status()
    assert status["last_success"]["tickers"] == 5
    assert status["last_success"]["alerts"] == 2


def test_record_scan_result_error(state):
    state.record_scan_result(success=False, tickers=0, alerts=0, error="timeout")
    status = state.get_status()
    assert "timeout" in status["last_error"]["message"]


def test_alerts_today_counts_todays_alerts(state):
    t0 = datetime.now(timezone.utc)  # use real now so today_start comparison is valid
    state.evaluate_alert_state(_snap(scanned_at=t0), above=True, cfg=_cfg())
    state.record_scan_result(success=True, tickers=1, alerts=1)
    status = state.get_status()
    assert status["alerts_today"] >= 1


# ── Active signals ────────────────────────────────────────────────────────────

def test_get_active_signals_empty_before_scan(state):
    assert state.get_active_signals("NVAX") == []


def test_get_active_signals_returns_contract_above_threshold(state):
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    snap = _snap(scanned_at=t0)
    state.record_snapshot(snap)
    state.evaluate_alert_state(snap, above=True, cfg=_cfg())
    state.record_scan_result(success=True, tickers=1, alerts=1)
    signals = state.get_active_signals("NVAX")
    assert len(signals) == 1
    assert signals[0]["ticker"] == "NVAX"
    assert signals[0]["strike"] == 8.0


def test_get_active_signals_excludes_below_threshold_contract(state):
    t0 = datetime(2026, 5, 26, 14, 0, tzinfo=timezone.utc)
    t1 = datetime(2026, 5, 26, 14, 15, tzinfo=timezone.utc)
    snap0 = _snap(scanned_at=t0)
    snap1 = _snap(scanned_at=t1)
    state.record_snapshot(snap0)
    state.evaluate_alert_state(snap0, above=True, cfg=_cfg())
    state.record_snapshot(snap1)
    state.evaluate_alert_state(snap1, above=False, cfg=_cfg())
    state.record_scan_result(success=True, tickers=1, alerts=0)
    signals = state.get_active_signals("NVAX")
    assert signals == []


def test_get_active_signals_no_signal_for_unknown_ticker(state):
    assert state.get_active_signals("AAPL") == []
