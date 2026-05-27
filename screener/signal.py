from dataclasses import dataclass
from datetime import datetime


@dataclass
class ContractSnapshot:
    ticker: str
    expiry: str           # "YYYY-MM-DD"
    strike: float
    right: str            # "C"
    open_interest: int
    volume: int
    bid: float
    ask: float
    stock_price: float
    stock_pct_change: float
    scanned_at: datetime  # UTC

    @property
    def mid_price(self) -> float:
        return (self.bid + self.ask) / 2

    @property
    def premium_traded(self) -> float:
        return self.mid_price * self.volume * 100

    @property
    def vol_oi_ratio(self) -> float:
        return self.volume / max(self.open_interest, 1)

    @property
    def contract_key(self) -> str:
        strike_str = f"{self.strike:g}"
        return f"{self.ticker} {self.expiry} {strike_str}C"


def is_above_threshold(snap: "ContractSnapshot", cfg) -> bool:
    """
    Returns True when all four signal conditions are met.
    cfg is a ScreenerConfig; typed as Any to avoid circular import.
    """
    if snap.vol_oi_ratio < cfg.volume_oi_ratio_threshold:
        return False
    if snap.volume < cfg.min_volume:
        return False
    if snap.open_interest < cfg.min_oi:
        return False
    if cfg.min_premium > 0 and snap.premium_traded < cfg.min_premium:
        return False
    return True
