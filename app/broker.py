"""
Thin wrapper around ib_insync.

Handles connection, qualifying contracts, submitting market orders,
reading current positions, and reading account equity.
"""
import logging
from ib_insync import IB, Stock, MarketOrder, util

from . import config

log = logging.getLogger(__name__)

_ib: IB = None


def connect() -> IB:
    """Connect to IB Gateway / TWS and return the IB instance."""
    global _ib
    _ib = IB()
    _ib.connect(config.IB_HOST, config.IB_PORT, clientId=config.IB_CLIENT_ID)
    log.info(f"Connected to IBKR at {config.IB_HOST}:{config.IB_PORT} "
             f"(clientId={config.IB_CLIENT_ID})")
    return _ib


def get_ib() -> IB:
    if _ib is None or not _ib.isConnected():
        return connect()
    return _ib


def get_contract(ticker: str = None):
    """Return a qualified Stock contract for *ticker* (default: config.TICKER)."""
    ib = get_ib()
    ticker = ticker or config.TICKER
    contract = Stock(ticker, "SMART", "USD")
    ib.qualifyContracts(contract)
    return contract


def get_equity() -> float:
    """Return current account net liquidation value in USD."""
    ib = get_ib()
    vals = {v.tag: v for v in ib.accountValues() if v.currency == "USD"}
    return float(vals["NetLiquidation"].value)


def get_position(ticker: str = None) -> dict:
    """
    Return current position for *ticker*.

    Returns dict with keys: qty (float), avg_cost (float).
    qty > 0 means long, < 0 means short, 0 means flat.
    """
    ib = get_ib()
    ticker = ticker or config.TICKER
    for pos in ib.positions():
        if pos.contract.symbol == ticker:
            return {"qty": pos.position, "avg_cost": pos.avgCost}
    return {"qty": 0.0, "avg_cost": 0.0}


def get_last_price(ticker: str = None) -> float:
    """Fetch the last traded price for *ticker* via a snapshot request."""
    ib = get_ib()
    ticker = ticker or config.TICKER
    contract = get_contract(ticker)
    ticker_data = ib.reqMktData(contract, "", True, False)
    ib.sleep(1)
    price = ticker_data.last or ticker_data.close
    ib.cancelMktData(contract)
    return float(price) if price else 0.0


def place_market_order(action: str, quantity: float) -> dict:
    """
    Place a market order.

    Parameters
    ----------
    action : "BUY" or "SELL"
    quantity : number of shares (fractional supported if account allows)

    Returns dict with fill_price and order_id once filled.
    """
    ib   = get_ib()
    contract = get_contract()
    order    = MarketOrder(action, quantity)
    trade    = ib.placeOrder(contract, order)
    # Wait up to 10 s for a fill
    for _ in range(20):
        ib.sleep(0.5)
        if trade.isDone():
            break
    fill_price = (trade.orderStatus.avgFillPrice
                  if trade.orderStatus.avgFillPrice
                  else 0.0)
    log.info(f"Order {action} {quantity} {config.TICKER} → fill=${fill_price:.4f}")
    return {"fill_price": fill_price, "order_id": trade.order.orderId}


def cancel_all_orders(ticker: str = None):
    """Cancel all open orders for *ticker*."""
    ib     = get_ib()
    ticker = ticker or config.TICKER
    for trade in ib.openTrades():
        if trade.contract.symbol == ticker:
            ib.cancelOrder(trade.order)
    log.info(f"Cancelled all open orders for {ticker}")


def disconnect():
    global _ib
    if _ib and _ib.isConnected():
        _ib.disconnect()
        log.info("Disconnected from IBKR")
