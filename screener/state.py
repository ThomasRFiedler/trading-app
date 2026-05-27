import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from screener.signal import ContractSnapshot

ET = ZoneInfo("America/New_York")


class ScreenerState:
    def __init__(self, db_path: str):
        self._db_path = db_path
        self._init_schema()

    @contextmanager
    def _conn(self):
        """Context manager yielding a plain connection (tuple rows)."""
        conn = sqlite3.connect(self._db_path)
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def _rconn(self):
        """Context manager yielding a connection with Row factory for named-column access."""
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._conn() as conn:
            conn.execute("PRAGMA journal_mode=WAL")
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS snapshots (
                    id INTEGER PRIMARY KEY,
                    ticker TEXT NOT NULL,
                    expiry TEXT NOT NULL,
                    strike REAL NOT NULL,
                    right TEXT NOT NULL,
                    open_interest INTEGER,
                    volume INTEGER,
                    mid_price REAL,
                    premium_traded REAL,
                    stock_price REAL,
                    stock_pct_change REAL,
                    scanned_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS alert_state (
                    ticker TEXT NOT NULL,
                    expiry TEXT NOT NULL,
                    strike REAL NOT NULL,
                    right TEXT NOT NULL,
                    first_alerted_at TEXT,
                    last_alerted_at TEXT,
                    last_above_threshold_at TEXT,
                    consecutive_below_scans INTEGER DEFAULT 0,
                    armed INTEGER DEFAULT 1,
                    PRIMARY KEY (ticker, expiry, strike, right)
                );
                CREATE TABLE IF NOT EXISTS scan_results (
                    id INTEGER PRIMARY KEY,
                    scanned_at TEXT NOT NULL,
                    success INTEGER NOT NULL,
                    tickers_scanned INTEGER DEFAULT 0,
                    alerts_fired INTEGER DEFAULT 0,
                    error_message TEXT
                );
            """)
            # executescript() issues an implicit COMMIT; no conn.commit() needed here

    def record_snapshot(self, snap: ContractSnapshot) -> None:
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO snapshots
                   (ticker, expiry, strike, right, open_interest, volume, mid_price,
                    premium_traded, stock_price, stock_pct_change, scanned_at)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (snap.ticker, snap.expiry, snap.strike, snap.right,
                 snap.open_interest, snap.volume, snap.mid_price,
                 snap.premium_traded, snap.stock_price, snap.stock_pct_change,
                 snap.scanned_at.isoformat()),
            )
            conn.commit()

    def evaluate_alert_state(self, snap: ContractSnapshot, above: bool, cfg) -> bool:
        """
        Returns True if an alert should fire.
        Updates alert_state accordingly.
        """
        key = (snap.ticker, snap.expiry, snap.strike, snap.right)
        now_iso = snap.scanned_at.isoformat()

        with self._rconn() as conn:
            row = conn.execute(
                """SELECT armed, first_alerted_at, last_alerted_at,
                          last_above_threshold_at, consecutive_below_scans
                   FROM alert_state WHERE ticker=? AND expiry=? AND strike=? AND right=?""",
                key,
            ).fetchone()

            if above:
                if row is None:
                    # First observation: fire alert, insert as suppressed
                    conn.execute(
                        """INSERT INTO alert_state
                           (ticker, expiry, strike, right, first_alerted_at, last_alerted_at,
                            last_above_threshold_at, consecutive_below_scans, armed)
                           VALUES (?,?,?,?,?,?,?,?,?)""",
                        (*key, now_iso, now_iso, now_iso, 0, 0),
                    )
                    conn.commit()
                    return True

                armed = bool(row["armed"])
                # Always advance the threshold timestamp and reset consecutive_below
                conn.execute(
                    """UPDATE alert_state
                       SET last_above_threshold_at=?, consecutive_below_scans=0
                       WHERE ticker=? AND expiry=? AND strike=? AND right=?""",
                    (now_iso, *key),
                )
                if armed:
                    conn.execute(
                        """UPDATE alert_state SET armed=0, last_alerted_at=?
                           WHERE ticker=? AND expiry=? AND strike=? AND right=?""",
                        (now_iso, *key),
                    )
                    conn.commit()
                    return True
                conn.commit()
                return False

            else:  # below threshold
                if row is None:
                    return False
                if bool(row["armed"]):
                    return False  # already armed, nothing to update

                new_below = row["consecutive_below_scans"] + 1
                last_above = datetime.fromisoformat(row["last_above_threshold_at"])
                if last_above.tzinfo is None:
                    last_above = last_above.replace(tzinfo=timezone.utc)
                elapsed_min = (snap.scanned_at - last_above).total_seconds() / 60

                cooldown_ok = elapsed_min >= cfg.alert_cooldown_min
                scans_ok = new_below >= cfg.rearm_scans
                new_armed = 1 if (cooldown_ok and scans_ok) else 0

                conn.execute(
                    """UPDATE alert_state SET consecutive_below_scans=?, armed=?
                       WHERE ticker=? AND expiry=? AND strike=? AND right=?""",
                    (new_below, new_armed, *key),
                )
                conn.commit()
                return False

    def record_scan_result(
        self, success: bool, tickers: int, alerts: int, error: str = None
    ) -> None:
        with self._conn() as conn:
            conn.execute(
                """INSERT INTO scan_results
                   (scanned_at, success, tickers_scanned, alerts_fired, error_message)
                   VALUES (?,?,?,?,?)""",
                (datetime.now(timezone.utc).isoformat(), int(success), tickers, alerts, error),
            )
            conn.commit()

    def get_status(self) -> dict:
        today_start = datetime.now(timezone.utc).replace(
            hour=0, minute=0, second=0, microsecond=0
        )
        with self._rconn() as conn:
            last_ok = conn.execute(
                """SELECT scanned_at, tickers_scanned, alerts_fired FROM scan_results
                   WHERE success=1 ORDER BY scanned_at DESC LIMIT 1"""
            ).fetchone()
            last_err = conn.execute(
                """SELECT scanned_at, error_message FROM scan_results
                   WHERE success=0 ORDER BY scanned_at DESC LIMIT 1"""
            ).fetchone()
            # Sum alerts_fired from scan_results today — counts actual alert events,
            # not distinct contracts (a re-armed contract firing twice counts as 2).
            alerts_today = conn.execute(
                "SELECT COALESCE(SUM(alerts_fired), 0) FROM scan_results WHERE scanned_at >= ?",
                (today_start.isoformat(),),
            ).fetchone()[0]

        result: dict = {"alerts_today": alerts_today}
        if last_ok:
            dt = datetime.fromisoformat(last_ok["scanned_at"]).astimezone(ET)
            result["last_success"] = {
                "time": dt.strftime("%H:%M ET"),
                "tickers": last_ok["tickers_scanned"],
                "alerts": last_ok["alerts_fired"],
            }
        if last_err:
            dt = datetime.fromisoformat(last_err["scanned_at"]).astimezone(ET)
            result["last_error"] = {
                "time": dt.strftime("%H:%M ET"),
                "message": last_err["error_message"] or "",
            }
        return result

    def get_active_signals(self, ticker: str) -> list[dict]:
        """
        Returns contracts for ticker where the latest snapshot coincides with
        last_above_threshold_at (i.e., signal is still live as of the last scan).
        """
        with self._rconn() as conn:
            last_scan = conn.execute(
                "SELECT scanned_at FROM scan_results WHERE success=1 ORDER BY scanned_at DESC LIMIT 1"
            ).fetchone()
            if not last_scan:
                return []

            rows = conn.execute(
                """SELECT s.ticker, s.expiry, s.strike, s.right,
                          s.open_interest, s.volume, s.mid_price, s.premium_traded,
                          s.stock_price, s.stock_pct_change, s.scanned_at,
                          a.last_above_threshold_at
                   FROM snapshots s
                   INNER JOIN (
                       SELECT ticker, expiry, strike, right, MAX(scanned_at) AS latest
                       FROM snapshots WHERE ticker = ?
                       GROUP BY ticker, expiry, strike, right
                   ) latest_s ON s.ticker=latest_s.ticker AND s.expiry=latest_s.expiry
                              AND s.strike=latest_s.strike AND s.right=latest_s.right
                              AND s.scanned_at=latest_s.latest
                   LEFT JOIN alert_state a ON s.ticker=a.ticker AND s.expiry=a.expiry
                                          AND s.strike=a.strike AND s.right=a.right
                   WHERE s.ticker = ?""",
                (ticker, ticker),
            ).fetchall()

        result = []
        for row in rows:
            snap_at = row["scanned_at"]
            above_at = row["last_above_threshold_at"]
            if not above_at or above_at < snap_at:
                continue
            vol_oi_ratio = row["volume"] / max(row["open_interest"], 1)
            result.append({
                "ticker": row["ticker"],
                "expiry": row["expiry"],
                "strike": row["strike"],
                "right": row["right"],
                "open_interest": row["open_interest"],
                "volume": row["volume"],
                "mid_price": row["mid_price"],
                "premium_traded": row["premium_traded"],
                "stock_price": row["stock_price"],
                "stock_pct_change": row["stock_pct_change"],
                "scanned_at": snap_at,
                "vol_oi_ratio": vol_oi_ratio,
            })
        return result
