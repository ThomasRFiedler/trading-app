import json


def load_watchlist(path: str) -> list[str]:
    with open(path) as f:
        tickers = json.load(f)
    seen = set()
    result = []
    for t in tickers:
        u = t.upper()
        if u not in seen:
            seen.add(u)
            result.append(u)
    return result
