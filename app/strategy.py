"""
Compute the weighted signal sum for the most recent bar.

Runs the full vectorized indicator matrix over the price history,
dots with the loaded weights, and returns the last value — O(n) but
called only once per bar interval.
"""
import numpy as np

from .indicators import compute_signals_matrix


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
    if price_df.empty or len(price_df) < 30:
        return 0.0

    weights_arr    = np.array(weights, dtype=np.float32)
    signals_matrix = compute_signals_matrix(price_df, ctx).astype(np.float32)
    signal_sums    = (signals_matrix * weights_arr).sum(axis=1)
    return float(signal_sums[-1])
