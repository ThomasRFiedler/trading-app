#!/usr/bin/env python3
"""
validate_params.py <params_file> <min_sharpe>

Exit 0 and print sharpe if params_file has sharpe >= min_sharpe.
Exit 1 and print sharpe if below threshold.
Exit 2 on usage error.

Used by run.sh deploy_params() so the gate logic is testable in isolation.
"""
import json
import sys


def validate(path: str, min_sharpe: float) -> tuple[bool, float]:
    with open(path) as f:
        p = json.load(f)
    sharpe = float(p.get("sharpe", 0.0))
    return sharpe >= min_sharpe, sharpe


if __name__ == "__main__":
    if len(sys.argv) != 3:
        print(f"Usage: {sys.argv[0]} <params_file> <min_sharpe>", file=sys.stderr)
        sys.exit(2)
    ok, sharpe = validate(sys.argv[1], float(sys.argv[2]))
    print(f"{sharpe:.4f}")
    sys.exit(0 if ok else 1)
