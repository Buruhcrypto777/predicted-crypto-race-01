"""Muara Trend Rider — risk-managed crypto momentum bot for predicted.gg.

Two modes share this file:

* Sandbox mode (no arguments): copy PREDICTED.json next to this file (or in
  /bot) into the output directory. This is what the make.fun grader runs,
  offline, twice, expecting byte-identical output.
* Live mode (``python3 main.py live --commit8 <sha8>``): read hourly candles
  from a public exchange feed, score a small crypto universe on trend and
  momentum, size positions by inverse volatility under a hard exposure cap,
  and place tagged paper orders on predicted.gg. Paper only: the venue is a
  simulation and no real money moves.

Strategy sketch
---------------
MPPM with gamma=10 punishes variance roughly five times harder than it
rewards mean return, so the book is built for steadiness, not lottery
tickets: diversified across liquid majors, tilted toward coins whose short
and medium trends agree, sized down when realized volatility rises, and
capped near 55% gross exposure with the rest in cash. Entries are split
into tranches so no single print decides the fill quality of a whole leg.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import statistics
import sys
import urllib.request
from dataclasses import dataclass
from pathlib import Path

# --------------------------------------------------------------------------
# Universe and risk constants
# --------------------------------------------------------------------------

UNIVERSE = ("BTC-USD", "ETH-USD", "SOL-USD", "AVAX-USD", "LINK-USD", "DOGE-USD")
MAX_EXPOSURE = 0.55          # gross crypto exposure cap, fraction of equity
MIN_EXPOSURE = 0.46          # floor when breadth is poor but not collapsing
MAX_SINGLE = 0.22            # per-coin cap, fraction of equity
MIN_LEGS = 4                 # diversification floor, even in a narrow tape
MIN_ORDERS = 15              # opening orders, split across legs as tranches
CANDLE_URL = "https://api.exchange.coinbase.com/products/{sym}/candles?granularity=3600"
PREDICTED_API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg")


@dataclass
class Signal:
    symbol: str
    price: float
    trend_fast: float      # price / EMA(8h) - 1
    trend_slow: float      # price / EMA(24h) - 1
    momentum_6h: float
    momentum_24h: float
    hourly_vol: float      # stdev of hourly log returns
    score: float = 0.0


def ema(values: list[float], span: int) -> float:
    """Exponential moving average of the tail of ``values``."""
    if not values:
        raise ValueError("ema of empty series")
    alpha = 2.0 / (span + 1.0)
    acc = values[0]
    for v in values[1:]:
        acc = alpha * v + (1.0 - alpha) * acc
    return acc


def fetch_closes(symbol: str, hours: int = 72) -> list[float]:
    """Hourly closes, oldest first, from the public Coinbase feed."""
    req = urllib.request.Request(
        CANDLE_URL.format(sym=symbol), headers={"User-Agent": "muara-trend-rider/1"}
    )
    with urllib.request.urlopen(req, timeout=20) as resp:
        rows = json.load(resp)
    # Rows are [time, low, high, open, close, volume], newest first.
    closes = [float(r[4]) for r in sorted(rows, key=lambda r: r[0])]
    return closes[-hours:]


def score_symbol(symbol: str, closes: list[float]) -> Signal:
    if len(closes) < 30:
        raise ValueError(f"{symbol}: only {len(closes)} candles")
    price = closes[-1]
    log_rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    sig = Signal(
        symbol=symbol,
        price=price,
        trend_fast=price / ema(closes, 8) - 1.0,
        trend_slow=price / ema(closes, 24) - 1.0,
        momentum_6h=price / closes[-7] - 1.0,
        momentum_24h=price / closes[-25] - 1.0,
        hourly_vol=statistics.pstdev(log_rets[-48:]) if len(log_rets) > 2 else 0.01,
    )
    # Agreement matters: a coin above both EMAs with positive momentum on
    # both horizons is a trend we can ride; disagreement is noise to fade.
    sig.score = (
        2.0 * sig.trend_fast
        + 1.5 * sig.trend_slow
        + 1.0 * sig.momentum_6h
        + 0.7 * sig.momentum_24h
    )
    return sig


def target_weights(signals: list[Signal]) -> dict[str, float]:
    """Map signals to equity-fraction weights under the exposure cap.

    Only coins with a positive score are held. Raw conviction is the score
    divided by hourly volatility (a Sharpe-flavoured tilt), softened with a
    square root so one hot coin cannot swallow the book, then normalised to
    the exposure target and clipped per coin with redistribution.
    """
    ranked = sorted(signals, key=lambda s: s.score, reverse=True)
    breadth = sum(1 for s in signals if s.score > 0) / max(len(signals), 1)
    exposure = MIN_EXPOSURE + (MAX_EXPOSURE - MIN_EXPOSURE) * breadth

    held = [s for s in ranked if s.score > 0][:5]
    if len(held) < MIN_LEGS:
        # A narrow tape still gets a diversified book: fill up with the
        # least-weak remaining coins rather than concentrating in two or
        # three names, whose idiosyncratic jumps gamma=10 punishes most.
        for s in ranked:
            if s not in held and s.score > -0.02:
                held.append(s)
            if len(held) >= MIN_LEGS:
                break
    # Exponential conviction keeps mildly negative diversifiers small but
    # present, and lets a genuinely strong trend lead without a hard cliff
    # at score == 0.
    raw = {s.symbol: math.exp(6.0 * s.score) / max(s.hourly_vol, 1e-4) for s in held}
    total = sum(raw.values())
    weights = {sym: exposure * v / total for sym, v in raw.items()}

    # Clip any leg above MAX_SINGLE and hand the excess to the uncapped legs.
    for _ in range(len(weights)):
        over = {s: w - MAX_SINGLE for s, w in weights.items() if w > MAX_SINGLE}
        if not over:
            break
        excess = sum(over.values())
        for sym in over:
            weights[sym] = MAX_SINGLE
        under = [s for s in weights if weights[s] < MAX_SINGLE]
        if not under:
            break
        room = sum(MAX_SINGLE - weights[s] for s in under)
        for sym in under:
            weights[sym] += excess * (MAX_SINGLE - weights[sym]) / room
    return weights


# --------------------------------------------------------------------------
# predicted.gg paper venue (live mode only; key comes from the environment)
# --------------------------------------------------------------------------

def venue(method: str, path: str, api_key: str, body: dict | None = None) -> dict:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        PREDICTED_API + path,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "muara-trend-rider/1",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.load(resp)


def plan_orders(
    weights: dict[str, float],
    signals: dict[str, Signal],
    equity: float,
    held_value: dict[str, float],
) -> list[dict]:
    """Buy orders (in tranches) that move the book toward target weights.

    Sells are deliberately absent from the opening plan: the race book is
    opened once, diversified, and then left to the trend; trimming is a
    separate, explicit decision, not an automatic churn loop.
    """
    legs = [s for s in weights if weights[s] * equity - held_value.get(s, 0.0) >= 250.0]
    tranches = max(3, math.ceil(MIN_ORDERS / max(len(legs), 1)))
    orders: list[dict] = []
    for symbol, weight in sorted(weights.items()):
        want = weight * equity
        gap = want - held_value.get(symbol, 0.0)
        if gap < 250.0:  # ignore dust-sized adjustments
            continue
        price = signals[symbol].price
        per_tranche = gap / tranches
        for _ in range(tranches):
            qty = per_tranche / price
            orders.append(
                {
                    "symbol": symbol,
                    "asset_class": "crypto",
                    "side": "buy",
                    "qty": f"{qty:.8f}".rstrip("0").rstrip("."),
                    "type": "market",
                    "time_in_force": "gtc",
                }
            )
    return orders


def run_live(commit8: str, start_n: int, dry_run: bool) -> int:
    api_key = os.environ.get("CT_API_KEY", "")
    if not dry_run and not api_key:
        print("CT_API_KEY is not set", file=sys.stderr)
        return 2

    signals = {}
    for symbol in UNIVERSE:
        try:
            signals[symbol] = score_symbol(symbol, fetch_closes(symbol))
        except Exception as exc:  # one bad feed must not sink the book
            print(f"skip {symbol}: {exc}", file=sys.stderr)
    if len(signals) < 3:
        print("too few live signals", file=sys.stderr)
        return 1

    weights = target_weights(list(signals.values()))
    for sym, sig in sorted(signals.items()):
        print(
            f"{sym:9s} px={sig.price:>12.4f} score={sig.score:+.4f} "
            f"vol/h={sig.hourly_vol:.4f} weight={weights.get(sym, 0.0):.3f}"
        )

    if dry_run:
        equity, held = 100_000.0, {}
    else:
        account = venue("GET", "/v1/account", api_key)
        equity = float(account.get("equity") or account.get("cash") or 0)
        positions = venue("GET", "/v1/positions", api_key)
        held = {}
        for pos in positions.get("items", positions.get("positions", [])):
            value = float(pos.get("market_value") or 0)
            if value:
                held[pos["symbol"]] = value
        print(f"equity={equity:.2f} held={held}")

    orders = plan_orders(weights, signals, equity, held)
    print(f"planned {len(orders)} orders, target exposure {sum(weights.values()):.3f}")
    if dry_run:
        for i, order in enumerate(orders, start=start_n):
            print(f"mf1.{commit8}.{i}", order)
        return 0

    n = start_n
    for order in orders:
        order["client_order_id"] = f"mf1.{commit8}.{n}"
        n += 1
        result = venue("POST", "/v1/orders", api_key, order)
        placed = result.get("order", result)
        print(
            f"{order['client_order_id']} {order['symbol']} qty={order['qty']} "
            f"status={placed.get('status')} filled={placed.get('filled_qty')}"
        )
    account = venue("GET", "/v1/account", api_key)
    print("account after:", json.dumps(account)[:500])
    return 0


# --------------------------------------------------------------------------
# Sandbox mode: hand the grader the bind file, byte for byte
# --------------------------------------------------------------------------

def run_sandbox() -> int:
    here = Path(__file__).resolve().parent
    candidates = [
        Path(os.environ["MAKEFUN_BOT_DIR"]) / "PREDICTED.json"
        if os.environ.get("MAKEFUN_BOT_DIR")
        else None,
        Path("/bot/PREDICTED.json"),
        here / "PREDICTED.json",
    ]
    src = next((c for c in candidates if c and c.is_file()), None)
    if src is None:
        print("PREDICTED.json not found", file=sys.stderr)
        return 1
    out_dir = Path(os.environ.get("MAKEFUN_OUTPUT_DIR", "/output"))
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        out_dir = here / "output"
        out_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, out_dir / "PREDICTED.json")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode")
    live = sub.add_parser("live", help="place tagged paper orders on predicted.gg")
    live.add_argument("--commit8", required=True, help="first 8 hex chars of the submitted commit")
    live.add_argument("--start-n", type=int, default=1)
    live.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    if args.mode == "live":
        return run_live(args.commit8, args.start_n, args.dry_run)
    return run_sandbox()


if __name__ == "__main__":
    raise SystemExit(main())
