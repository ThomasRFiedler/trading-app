import logging
from ib_insync import IB

log = logging.getLogger(__name__)
_ib: IB = None


def get_ib(host: str = "127.0.0.1", port: int = 4002, client_id: int = 2) -> IB:
    global _ib
    if _ib is None or not _ib.isConnected():
        _ib = IB()
        _ib.connect(host, port, clientId=client_id)
        log.info(f"Screener connected to IBKR {host}:{port} clientId={client_id}")
    return _ib


def is_connected() -> bool:
    """Thread-safe read-only check — never mutates _ib or reconnects."""
    return _ib is not None and _ib.isConnected()


def disconnect() -> None:
    global _ib
    if _ib and _ib.isConnected():
        _ib.disconnect()
        log.info("Screener disconnected from IBKR")
