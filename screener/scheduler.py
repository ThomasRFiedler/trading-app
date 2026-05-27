import logging
import threading
from datetime import datetime
from zoneinfo import ZoneInfo

import exchange_calendars as xcals
from apscheduler.schedulers.background import BackgroundScheduler

from screener.config import ScreenerConfig
from screener.state import ScreenerState

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
_NYSE = xcals.get_calendar("XNYS")
_scan_lock = threading.Lock()


def is_market_open(dt: datetime = None) -> bool:
    dt = dt or datetime.now(ET)
    try:
        if not _NYSE.is_session(dt.date()):
            return False
    except Exception:
        return False
    open_time = dt.replace(hour=9, minute=30, second=0, microsecond=0)
    close_time = dt.replace(hour=16, minute=0, second=0, microsecond=0)
    return open_time <= dt < close_time


def run_scan(cfg: ScreenerConfig, state: ScreenerState, send_alert_fn) -> None:
    from screener.ibkr_client import get_ib
    from screener.universe import load_watchlist
    from screener.options import fetch_ticker_snapshots
    from screener.signal import is_above_threshold
    from screener.alert import format_alert

    if not cfg.screener_enabled:
        log.info("Screener disabled, skipping scan")
        return
    if not is_market_open():
        log.debug("Market closed, skipping scan")
        return
    if not _scan_lock.acquire(blocking=False):
        log.warning("Scan already in progress, skipping tick")
        return

    tickers_scanned = 0
    alerts_fired = 0
    error_msg = None

    try:
        ib = get_ib(cfg.ib_host, cfg.ib_port, cfg.screener_client_id)
        watchlist = load_watchlist(cfg.watchlist_file)

        for ticker in watchlist:
            try:
                snapshots = fetch_ticker_snapshots(ib, ticker, cfg)
                tickers_scanned += 1
                for snap in snapshots:
                    above = is_above_threshold(snap, cfg)
                    state.record_snapshot(snap)
                    if state.evaluate_alert_state(snap, above, cfg):
                        send_alert_fn(format_alert(snap))
                        alerts_fired += 1
            except Exception as e:
                log.warning(f"Error scanning {ticker}: {e}")
                if error_msg is None:  # keep first failure
                    error_msg = f"{ticker}: {e}"

        state.record_scan_result(
            success=True, tickers=tickers_scanned, alerts=alerts_fired, error=error_msg
        )
        log.info(f"Scan complete: {tickers_scanned} tickers, {alerts_fired} alerts")

    except Exception as e:
        log.error(f"Scan failed: {e}")
        state.record_scan_result(
            success=False, tickers=tickers_scanned, alerts=alerts_fired, error=str(e)
        )
    finally:
        _scan_lock.release()


class ScreenerScheduler:
    def __init__(self, cfg: ScreenerConfig, state: ScreenerState, send_alert_fn):
        self._cfg = cfg
        self._state = state
        self._send_alert_fn = send_alert_fn
        self._scheduler = BackgroundScheduler(timezone="America/New_York")

    def start(self) -> None:
        self._scheduler.add_job(
            self._job,
            "interval",
            minutes=self._cfg.scan_interval_min,
            id="scan",
        )
        self._scheduler.start()
        log.info(f"Scheduler started, interval={self._cfg.scan_interval_min}m")

    def stop(self) -> None:
        self._scheduler.shutdown(wait=False)

    def trigger_now(self) -> str:
        """
        Trigger an immediate scan.
        Returns: "triggered", "running", or "market_closed".
        """
        if _scan_lock.locked():
            return "running"
        if not is_market_open():
            return "market_closed"
        t = threading.Thread(target=self._job, daemon=True, name="manual-scan")
        t.start()
        return "triggered"

    def _job(self) -> None:
        run_scan(self._cfg, self._state, self._send_alert_fn)
