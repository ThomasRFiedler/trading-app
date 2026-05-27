import asyncio
import logging
import threading
from datetime import date, datetime
from zoneinfo import ZoneInfo

from telegram import Update
from telegram.ext import (
    Application,
    CommandHandler,
    ContextTypes,
    MessageHandler,
    filters,
)

from screener.signal import ContractSnapshot

log = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")


def format_alert(snap: ContractSnapshot) -> str:
    expiry_date = date.fromisoformat(snap.expiry)
    dte = (expiry_date - snap.scanned_at.astimezone(ET).date()).days
    strike_str = f"{snap.strike:g}"
    seen = snap.scanned_at.astimezone(ET).strftime("%H:%M ET")
    pct_str = f"{snap.stock_pct_change:+.1%}"
    ratio = snap.vol_oi_ratio
    return (
        f"🚨 {snap.ticker} — unusual call flow\n"
        f"{snap.expiry} {strike_str}C | {dte} DTE\n"
        f"Vol {snap.volume:,} | OI {snap.open_interest:,} | Vol/OI {ratio:.1f}×\n"
        f"Premium ~${snap.premium_traded:,.0f} | Stock ${snap.stock_price:.2f} ({pct_str})\n"
        f"Seen {seen}"
    )


class ScreenerBot:
    def __init__(self, cfg, state, scheduler):
        self._cfg = cfg
        self._state = state
        self._scheduler = scheduler
        self._app = None
        self._loop: asyncio.AbstractEventLoop = None
        self._thread: threading.Thread = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True, name="telegram-bot")
        self._thread.start()

    def stop(self) -> None:
        if self._loop and not self._loop.is_closed() and self._app:
            async def _stop():
                await self._app.updater.stop()
                await self._app.stop()
            asyncio.run_coroutine_threadsafe(_stop(), self._loop)

    def send(self, message: str) -> None:
        if self._loop and not self._loop.is_closed():
            asyncio.run_coroutine_threadsafe(self._send_async(message), self._loop)

    async def _send_async(self, message: str) -> None:
        try:
            await self._app.bot.send_message(chat_id=self._cfg.telegram_chat_id, text=message)
        except Exception as e:
            log.warning(f"Telegram send failed: {e}; retrying once")
            try:
                await self._app.bot.send_message(chat_id=self._cfg.telegram_chat_id, text=message)
            except Exception as e2:
                log.error(f"Telegram retry failed: {e2}")

    def _run(self) -> None:
        self._loop = asyncio.new_event_loop()
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._start_polling())
        except Exception as e:
            log.error(f"Telegram bot crashed: {e}")

    async def _start_polling(self) -> None:
        self._app = Application.builder().token(self._cfg.telegram_bot_token).build()
        self._app.add_handler(
            MessageHandler(filters.TEXT & filters.Regex(r"(?i)^why\s+\S+"), self._handle_why)
        )
        self._app.add_handler(CommandHandler("scan", self._handle_scan))
        self._app.add_handler(CommandHandler("status", self._handle_status))
        self._app.add_handler(CommandHandler("watchlist", self._handle_watchlist))
        async with self._app:
            await self._app.start()
            await self._app.updater.start_polling()
            await asyncio.Event().wait()  # run until cancelled

    async def _handle_why(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        parts = update.message.text.strip().split()
        ticker = parts[1].upper() if len(parts) > 1 else ""
        signals = self._state.get_active_signals(ticker)
        if not signals:
            await update.message.reply_text(f"No active signal for {ticker}.")
            return
        lines = []
        for s in signals:
            snap_date = datetime.fromisoformat(s["scanned_at"]).astimezone(ET).date()
            dte = (date.fromisoformat(s["expiry"]) - snap_date).days
            vol_oi = s["vol_oi_ratio"]
            lines.append(
                f"{s['ticker']} {s['expiry']} {s['strike']:g}C | {dte} DTE\n"
                f"Vol {s['volume']:,} | OI {s['open_interest']:,} | Vol/OI {vol_oi:.1f}×\n"
                f"Premium ~${s['premium_traded']:,.0f} | Stock ${s['stock_price']:.2f}\n"
                f"Seen {s['scanned_at']}"
            )
        await update.message.reply_text("\n\n".join(lines))

    async def _handle_scan(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        result = self._scheduler.trigger_now()
        replies = {
            "triggered": "Scan triggered.",
            "running": "Scan in progress — try again shortly.",
            "market_closed": "Market is closed.",
        }
        await update.message.reply_text(replies.get(result, "Unknown state."))

    async def _handle_status(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        from screener.ibkr_client import is_connected
        ibkr_str = (
            f"connected (clientId={self._cfg.screener_client_id})"
            if is_connected()
            else "disconnected"
        )
        status = self._state.get_status()
        lines = [
            f"Screener: {'ENABLED' if self._cfg.screener_enabled else 'DISABLED'}",
            f"IBKR: {ibkr_str}",
        ]
        if "last_success" in status:
            s = status["last_success"]
            lines.append(f"Last scan: {s['time']} ✓ ({s['tickers']} tickers, {s['alerts']} alerts)")
        if "last_error" in status:
            e = status["last_error"]
            lines.append(f"Last error: {e['time']} — {e['message']}")
        lines.append(f"Alerts today: {status['alerts_today']}")
        await update.message.reply_text("\n".join(lines))

    async def _handle_watchlist(self, update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
        from screener.universe import load_watchlist
        tickers = load_watchlist(self._cfg.watchlist_file)
        await update.message.reply_text(
            f"Watchlist ({len(tickers)} tickers):\n" + ", ".join(tickers)
        )
