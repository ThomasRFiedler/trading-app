import logging
import signal
import sys
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
)
log = logging.getLogger(__name__)


def main() -> None:
    from screener.config import load_config
    from screener.state import ScreenerState
    from screener.alert import ScreenerBot
    from screener.scheduler import ScreenerScheduler

    cfg = load_config()
    state = ScreenerState(str(Path(__file__).parent / "screener.db"))

    # Late-bound send callback so bot and scheduler can reference each other
    # without a circular constructor dependency.
    _bot_holder: list = []

    def send_alert(msg: str) -> None:
        if _bot_holder:
            _bot_holder[0].send(msg)

    scheduler = ScreenerScheduler(cfg, state, send_alert)
    bot = ScreenerBot(cfg, state, scheduler)
    _bot_holder.append(bot)

    bot.start()
    scheduler.start()
    log.info("Options screener running. Ctrl-C to stop.")

    def _shutdown(sig, frame) -> None:
        log.info("Shutting down screener...")
        bot.stop()
        scheduler.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, _shutdown)
    signal.signal(signal.SIGTERM, _shutdown)
    signal.pause()


if __name__ == "__main__":
    main()
