"""
Entry point.

    python run.py

Configure via .env (copy .env.example → .env first).
IB Gateway or TWS must be running and accepting API connections.
"""
import logging
import sys
from app import config

# ── Logging setup ─────────────────────────────────────────────────────────────
fmt = "%(asctime)s  %(levelname)-8s  %(name)s — %(message)s"
logging.basicConfig(
    level=logging.INFO,
    format=fmt,
    handlers=[
        logging.StreamHandler(sys.stdout),
        logging.FileHandler(config.LOG_FILE),
    ],
)

from app.trader import run

if __name__ == "__main__":
    run()
