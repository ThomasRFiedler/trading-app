"""
Compute the weighted signal sum for the most recent bar.

Runs the full vectorized indicator matrix over the price history,
dots with the loaded weights, and returns the last value — O(n) but
called only once per bar interval.
"""
import numpy as np

from .indicators import INDICATORS, compute_signals_matrix


def compute_with_breakdown(price_df, ctx: dict, weights: list) -> tuple:
    """
    Return (signal_sum, breakdown) for the latest bar.

    breakdown is a list of dicts, one per indicator:
        name         : short indicator name
        raw          : int  — raw signal: -1, 0, or +1
        weight       : float — weight from the deployed params
        contribution : float — raw * weight (what this indicator adds to the sum)
        zeroed       : bool  — True when weight == 0.0 (disabled in params)

    Returns (0.0, []) when there is not enough data to compute signals.
    """
    if price_df.empty or len(price_df) < 30:
        return 0.0, []

    weights_arr    = np.array(weights, dtype=np.float32)
    signals_matrix = compute_signals_matrix(price_df, ctx).astype(np.float32)
    last_signals   = signals_matrix[-1]           # (n_indicators,) raw signals
    contributions  = last_signals * weights_arr   # (n_indicators,) weighted

    breakdown = []
    for j, (ind_fn, _) in enumerate(INDICATORS):
        w    = float(weights_arr[j])
        raw  = int(last_signals[j])
        breakdown.append({
            "name":         ind_fn.__name__.replace("indicator_", ""),
            "raw":          raw,
            "weight":       w,
            "contribution": float(contributions[j]),
            "zeroed":       w == 0.0,
        })

    return float(contributions.sum()), breakdown


def compute(price_df, ctx: dict, weights: list) -> float:
    """
    Return the weighted signal sum for the latest bar.

    Parameters
    ----------
    price_df : pd.DataFrame
        Intraday OHLCV DataFrame (full history, not just last bar).
    ctx : dict
        Context dict from feed.fetch_context().
    weights : list[float]
        Per-indicator weights from the loaded params file.

    Returns
    -------
    float  — positive = bullish consensus, negative = bearish consensus.
    """
    signal_sum, _ = compute_with_breakdown(price_df, ctx, weights)
    return signal_sum
