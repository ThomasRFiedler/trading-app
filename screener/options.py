import logging
from datetime import date, datetime, timezone
from ib_insync import IB, Stock, Option
from screener.signal import ContractSnapshot
from screener.config import ScreenerConfig

log = logging.getLogger(__name__)


def _build_option_contracts(
    ticker: str,
    chain_params: list,
    stock_price: float,
    cfg: ScreenerConfig,
    today: date = None,
) -> list:
    today = today or date.today()
    contracts = []
    for params in chain_params:
        if params.exchange != "SMART":
            continue
        for expiry_str in params.expirations:
            expiry_date = datetime.strptime(expiry_str, "%Y%m%d").date()
            dte = (expiry_date - today).days
            if dte < 0 or dte > cfg.max_dte:
                continue
            for strike in params.strikes:
                if abs(strike - stock_price) / stock_price > cfg.strike_band_pct:
                    continue
                contracts.append(Option(ticker, expiry_str, strike, "C", "SMART"))

    contracts.sort(
        key=lambda c: (
            (datetime.strptime(c.lastTradeDateOrContractMonth, "%Y%m%d").date() - today).days,
            abs(c.strike - stock_price),
        )
    )
    return contracts[: cfg.max_contracts_per_ticker]


def _filter_contracts(contracts: list, stock_price: float, cfg: ScreenerConfig) -> list:
    today = date.today()
    out = []
    for c in contracts:
        expiry_date = datetime.strptime(c.lastTradeDateOrContractMonth, "%Y%m%d").date()
        dte = (expiry_date - today).days
        if dte < 0 or dte > cfg.max_dte:
            continue
        if abs(c.strike - stock_price) / stock_price > cfg.strike_band_pct:
            continue
        out.append(c)
    return out


def _fetch_stock_price(ib: IB, ticker: str) -> tuple[float, float]:
    """Returns (current_price, pct_change_vs_prior_close)."""
    contract = Stock(ticker, "SMART", "USD")
    ib.qualifyContracts(contract)
    td = ib.reqMktData(contract, "", snapshot=True)
    ib.sleep(1)
    price = float(td.last or td.close or 0.0)
    prior_close = float(td.close or 0.0)
    pct_change = (price - prior_close) / prior_close if prior_close else 0.0
    ib.cancelMktData(contract)
    return price, pct_change


def fetch_ticker_snapshots(
    ib: IB, ticker: str, cfg: ScreenerConfig
) -> list[ContractSnapshot]:
    """Fetch all qualifying call option snapshots for one ticker."""
    try:
        stock_price, stock_pct_change = _fetch_stock_price(ib, ticker)
    except Exception as e:
        log.warning(f"{ticker}: stock price fetch failed: {e}")
        return []

    if not stock_price:
        log.warning(f"{ticker}: stock price is 0, skipping")
        return []

    stock_contract = Stock(ticker, "SMART", "USD")
    ib.qualifyContracts(stock_contract)
    chain_params = ib.reqSecDefOptParams(
        ticker, "", "STK", stock_contract.conId
    )
    if not chain_params:
        log.warning(f"{ticker}: no option chain params returned")
        return []

    contracts = _build_option_contracts(
        ticker, chain_params, stock_price, cfg
    )
    if not contracts:
        return []

    try:
        qualified = ib.qualifyContracts(*contracts)
    except Exception as e:
        log.warning(f"{ticker}: contract qualify failed: {e}")
        raise

    tickers_data = []
    for c in qualified:
        td = ib.reqMktData(c, "101", snapshot=True)
        tickers_data.append((c, td))

    ib.sleep(2)

    snapshots = []
    now = datetime.now(timezone.utc)
    for contract, td in tickers_data:
        bid = float(td.bid or 0.0)
        ask = float(td.ask or 0.0)
        if bid <= 0 and ask <= 0:
            ib.cancelMktData(contract)
            continue
        expiry_str = datetime.strptime(
            contract.lastTradeDateOrContractMonth, "%Y%m%d"
        ).date().isoformat()
        snapshots.append(
            ContractSnapshot(
                ticker=ticker,
                expiry=expiry_str,
                strike=contract.strike,
                right="C",
                open_interest=int(td.openInterest or 0),
                volume=int(td.volume or 0),
                bid=bid,
                ask=ask,
                stock_price=stock_price,
                stock_pct_change=stock_pct_change,
                scanned_at=now,
            )
        )
        ib.cancelMktData(contract)

    return snapshots
