"""Backtest short-hold perp signals on Hyperliquid: RSI, funding extremes, both (paper research).

Rock's question: can a 15, 30 or 60 minute long/short on a perp be called from
RSI or from crowd positioning (funding)? At each 15 m candle close a signal may
open a position, held a fixed 1, 2 or 4 candles, one position per coin at a time.

Signals, all with fixed textbook thresholds (nothing is fitted, so the whole
window is out of sample; the two halves are reported to show stability):
- rsi: RSI(14) on 15 m closes; above 70 short, below 30 long.
- rsi_flat: rsi, only while price is within 1.5% of its 24 h EMA (a range, not a trend).
- funding: the latest hourly funding rate against its trailing 7 days; above the
  90th percentile (longs crowded) short, below the 10th long.
- rsi_funding: rsi and funding agree.
- momentum: the opposite of rsi (above 70 long, below 30 short), to check the sign.
- random: a coin flip at the same rate as rsi, the bar to beat.

Net per trade = side x return - round-trip cost - funding paid while held.
Costs: taker 0.045% a side plus 0.02% slippage a side; maker (0.015% a side,
no slippage) is shown as a best case. Candles are Hyperliquid's own (the API
keeps the latest 5000, ~52 days of 15 m).

Run from the repo root: python -u tools/perp_signal_backtest.py
"""

import bisect
import random
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from carry_majors_backtest import HL, funding_history, post  # noqa: E402

COINS = ["BTC", "ETH", "SOL", "HYPE"]
BAR_MS = 15 * 60 * 1000
N_BARS = 5000
HOLDS = [1, 2, 4]
TAKER_RT = 2 * (0.00045 + 0.0002)
MAKER_RT = 2 * 0.00015
RSI_N = 14
EMA_N = 96
FUND_LOOK_H = 168
SIGNALS = ["rsi", "rsi_flat", "funding", "rsi_funding", "momentum", "random"]


def hl_candles(coin: str) -> list[tuple[int, float]]:
    """(open_time_ms, close) for the latest N_BARS 15 m candles."""
    end = int(time.time() * 1000)
    start = end - N_BARS * BAR_MS
    out: dict[int, float] = {}
    t = start
    while t < end:
        rows = post(HL, {"type": "candleSnapshot",
                         "req": {"coin": coin, "interval": "15m", "startTime": t, "endTime": end}})
        if not rows:
            break
        for r in rows:
            out[int(r["t"])] = float(r["c"])
        nt = int(rows[-1]["t"]) + BAR_MS
        if nt <= t:
            break
        t = nt
        time.sleep(0.3)
    return sorted(out.items())


def rsi(closes: list[float], n: int) -> list[float | None]:
    """Wilder RSI; None until n changes have been seen."""
    out: list[float | None] = [None] * len(closes)
    gain = loss = 0.0
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        g, lo = max(d, 0.0), max(-d, 0.0)
        if i <= n:
            gain += g / n
            loss += lo / n
            if i < n:
                continue
        else:
            gain = (gain * (n - 1) + g) / n
            loss = (loss * (n - 1) + lo) / n
        out[i] = 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)
    return out


def ema(xs: list[float], n: int) -> list[float]:
    k = 2 / (n + 1)
    out = [xs[0]]
    for x in xs[1:]:
        out.append(out[-1] + k * (x - out[-1]))
    return out


def funding_side(fund: list[tuple[int, float]], t_ms: int) -> tuple[int, float]:
    """(side, latest rate) from funding known at t_ms: -1 crowded long, +1 crowded short."""
    times = [f[0] for f in fund]
    j = bisect.bisect_right(times, t_ms) - 1
    if j < FUND_LOOK_H:
        return 0, 0.0
    window = sorted(f[1] for f in fund[j - FUND_LOOK_H: j])
    rate = fund[j][1]
    hi = window[int(0.9 * len(window))]
    lo = window[int(0.1 * len(window))]
    if rate > hi:
        return -1, rate
    if rate < lo:
        return 1, rate
    return 0, rate


def side_for(sig: str, r: float | None, flat: bool, fside: int, rng: random.Random,
             rsi_rate: float) -> int:
    if r is None:
        return 0
    rs = -1 if r > 70 else (1 if r < 30 else 0)
    if sig == "rsi":
        return rs
    if sig == "rsi_flat":
        return rs if flat else 0
    if sig == "funding":
        return fside
    if sig == "rsi_funding":
        return rs if rs and rs == fside else 0
    if sig == "momentum":
        return -rs
    if sig == "random":
        return rng.choice((-1, 1)) if rng.random() < rsi_rate else 0
    return 0


def simulate(coin: str, bars: list[tuple[int, float]], fund: list[tuple[int, float]],
             sig: str, hold: int, seed: int = 7) -> list[tuple[int, float, float]]:
    """Trades as (entry_index, gross return incl. funding, side)."""
    closes = [c for _, c in bars]
    rs = rsi(closes, RSI_N)
    em = ema(closes, EMA_N)
    fired = sum(1 for r in rs if r is not None and (r > 70 or r < 30))
    rsi_rate = fired / max(1, len(rs))
    rng = random.Random(f"{seed}{coin}{hold}")
    out = []
    i = EMA_N
    while i + hold < len(bars):
        close_t = bars[i][0] + BAR_MS
        fside, rate = funding_side(fund, close_t)
        flat = abs(closes[i] / em[i] - 1) < 0.015
        side = side_for(sig, rs[i], flat, fside, rng, rsi_rate)
        if not side:
            i += 1
            continue
        ret = closes[i + hold] / closes[i] - 1
        fpaid = side * rate * hold / 4
        out.append((i, side * ret - fpaid, side))
        i += hold
    return out


def stats(nets: list[float]) -> str:
    if not nets:
        return "      0 trades"
    m = statistics.mean(nets)
    sd = statistics.pstdev(nets) or 1e-12
    t = m / sd * len(nets) ** 0.5
    win = sum(1 for x in nets if x > 0) / len(nets)
    return (f"{len(nets):6d} trades  win {win:5.1%}  mean {m * 100:+.3f}%  "
            f"sum {sum(nets) * 100:+7.1f}%  t {t:+5.2f}")


def main() -> None:
    data = {}
    for coin in COINS:
        bars = hl_candles(coin)
        fund = funding_history(coin, bars[0][0] - (FUND_LOOK_H + 2) * 3600_000) if bars else []
        print(f"{coin}: {len(bars)} candles, {len(fund)} funding rows")
        if len(bars) > 500 and len(fund) > FUND_LOOK_H:
            data[coin] = (bars, fund)
    if not data:
        print("no data")
        return
    first = min(b[0][0] for b, _ in data.values())
    last = max(b[-1][0] for b, _ in data.values())
    print(f"window {time.strftime('%Y-%m-%d', time.gmtime(first / 1000))} .. "
          f"{time.strftime('%Y-%m-%d %H:%M', time.gmtime(last / 1000))} UTC")
    for coin, (bars, _) in data.items():
        print(f"  {coin} buy and hold {(bars[-1][1] / bars[0][1] - 1) * 100:+.1f}%")
    print("\nNet per trade after costs; t above ~2 is worth a look, below is noise.")
    for hold in HOLDS:
        print(f"\n=== hold {hold * 15} min")
        for sig in SIGNALS:
            gross_all, halves = [], ([], [])
            per_coin = {}
            for coin, (bars, fund) in data.items():
                tr = simulate(coin, bars, fund, sig, hold)
                per_coin[coin] = [g - TAKER_RT for _, g, _ in tr]
                gross_all += [g for _, g, _ in tr]
                mid = len(bars) // 2
                for i, g, _ in tr:
                    halves[0 if i < mid else 1].append(g - TAKER_RT)
            print(f"{sig:12s} taker {stats([g - TAKER_RT for g in gross_all])}")
            print(f"{'':12s} maker {stats([g - MAKER_RT for g in gross_all])}")
            print(f"{'':12s} gross {stats(gross_all)}")
            print(f"{'':12s} 1st half {stats(halves[0])}")
            print(f"{'':12s} 2nd half {stats(halves[1])}")
            print("             " + "  ".join(
                f"{c} {statistics.mean(v) * 100:+.3f}%/{len(v)}" if v else f"{c} -"
                for c, v in per_coin.items()))


if __name__ == "__main__":
    main()
