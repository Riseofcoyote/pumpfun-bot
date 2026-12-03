"""Backtest trend rules that can go short, as on Hyperliquid perps (paper research).

carry_majors_backtest.py found every long-or-cash rule lost money over the last
~9 months, a falling market. This lets the same trend rules short: a perp
position of +1 (long), -1 (short) or 0, sized at the account's equity (1x).

Per hour the position earns pos x the coin's 1 h return and pays pos x the
Hyperliquid funding rate (a short is paid when funding is positive). Each change
of position pays per unit traded: the taker fee plus slippage. Prices are
Coinbase 1 h candles (two years; Hyperliquid's own candle API keeps only the
latest 5000); funding is Hyperliquid's hourly history for the same coin.

Three modes per rule: long/short (always picks a side, or flat for breakouts),
short-only and long-only, so a result can be told apart from "the market fell".
Parameters are picked on the first 60% by the median coin's Sharpe and the last
40% is reported untouched, with its two halves and a doubled-cost pass.
Survivorship caveat: coins that are still listed and liquid today.

Run from the repo root: python -u tools/perp_trend_backtest.py
"""

import math
import statistics
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from carry_majors_backtest import (  # noqa: E402
    DAYS,
    H_PER_YEAR,
    PERP_FEE,
    TRAIN,
    candles,
    ema,
    funding_history,
)

# Coinbase product -> Hyperliquid perp.
COINS = {
    "BTC": "BTC", "ETH": "ETH", "SOL": "SOL", "XRP": "XRP", "DOGE": "DOGE",
    "SUI": "SUI", "AVAX": "AVAX", "LINK": "LINK", "ADA": "ADA", "BONK": "kBONK",
    "WIF": "WIF", "PENGU": "PENGU", "TRUMP": "TRUMP", "POPCAT": "POPCAT",
}
MAJOR = {"BTC", "ETH", "SOL", "XRP", "DOGE"}
# Slippage per side on top of the taker fee, at a few thousand dollars.
SLIP_MAJOR = 0.0005
SLIP_ALT = 0.001

GRIDS = {
    "ema": [(f, s) for f in (12, 24, 48) for s in (72, 168, 336) if f < s],
    "donchian": [(u, d) for u in (24, 72, 168) for d in (12, 48, 96)],
    "tsmom": [(n,) for n in (72, 168, 336, 720)],
}
LABEL = {
    "ema": "EMA trend (fast h, slow h): long over, short under",
    "donchian": "breakout (n h, m h): long over the n-h high / short under the n-h low, "
                "out on the m-h opposite extreme",
    "tsmom": "momentum (n h): long if up over n h, short if down",
}
MODES = ("ls", "short", "long")


def rolling_extreme(xs: list[float], n: int, hi: bool) -> list[float]:
    """out[i] = max (or min) of xs[i-n:i], the n bars before i; nan until n bars exist."""
    from collections import deque

    out = [float("nan")] * len(xs)
    q: deque = deque()
    for i in range(len(xs)):
        if i >= n:
            out[i] = xs[q[0]]
        while q and (xs[q[-1]] <= xs[i] if hi else xs[q[-1]] >= xs[i]):
            q.pop()
        q.append(i)
        while q[0] <= i - n:
            q.popleft()
    return out


def signal(fam: str, p: tuple, bars) -> list[int]:
    """Desired position after each bar's close: +1, -1 or 0."""
    c = [b[4] for b in bars]
    hi = [b[2] for b in bars]
    lo = [b[3] for b in bars]
    n = len(c)
    pos = [0] * n
    if fam == "ema":
        f, s = ema(c, p[0]), ema(c, p[1])
        for i in range(p[1], n):
            pos[i] = 1 if f[i] > s[i] else -1
    elif fam == "donchian":
        up, dn = p
        hu, lu = rolling_extreme(hi, up, True), rolling_extreme(lo, up, False)
        hd, ld = rolling_extreme(hi, dn, True), rolling_extreme(lo, dn, False)
        cur = 0
        for i in range(max(up, dn), n):
            if cur == 1 and c[i] < ld[i]:
                cur = 0
            elif cur == -1 and c[i] > hd[i]:
                cur = 0
            if c[i] > hu[i]:
                cur = 1
            elif c[i] < lu[i]:
                cur = -1
            pos[i] = cur
    elif fam == "tsmom":
        for i in range(p[0], n):
            pos[i] = 1 if c[i] > c[i - p[0]] else -1
    return pos


def apply_mode(pos: list[int], mode: str) -> list[int]:
    if mode == "short":
        return [min(x, 0) for x in pos]
    if mode == "long":
        return [max(x, 0) for x in pos]
    return pos


def evaluate(bars, fund: dict, pos, lo: int, hi: int, cost: float) -> dict:
    """Equity over bars[lo:hi] at 1x; position decided at a close, held to the next."""
    eq, peak, mdd, prev = 1.0, 1.0, 0.0, 0
    trades, entry, rets, fund_paid, short_h, long_h = [], None, [], 0.0, 0, 0
    for i in range(lo, hi - 1):
        want = pos[i]
        if want != prev:
            if prev != 0 and entry is not None:
                eq *= 1 - cost
                trades.append(eq / entry - 1)
                entry = None
            if want != 0:
                eq *= 1 - cost
                entry = eq
            prev = want
        r = bars[i + 1][4] / bars[i][4] - 1
        f = fund.get(bars[i + 1][0], 0.0)
        step = prev * r - prev * f
        fund_paid += prev * f
        short_h += prev < 0
        long_h += prev > 0
        eq *= 1 + step
        rets.append(step)
        peak = max(peak, eq)
        mdd = max(mdd, 1 - eq / peak)
        if eq <= 0:
            eq = 0.0
            break
    if prev != 0 and entry is not None and eq > 0:
        eq *= 1 - cost
        trades.append(eq / entry - 1)
    sd = statistics.pstdev(rets) if len(rets) > 1 else 0.0
    wins = sum(t for t in trades if t > 0)
    losses = -sum(t for t in trades if t < 0)
    span = max(hi - lo - 1, 1)
    return {
        "ret": eq - 1,
        "bh": bars[hi - 1][4] / bars[lo][4] - 1,
        "mdd": mdd,
        "n": len(trades),
        "avg": statistics.fmean(trades) if trades else 0.0,
        "pf": wins / losses if losses else float("inf"),
        "sharpe": statistics.fmean(rets) / sd * math.sqrt(H_PER_YEAR) if sd else 0.0,
        "fund": fund_paid,
        "short": short_h / span,
        "long": long_h / span,
    }


def load():
    start_ms = int((time.time() - DAYS * 86400) * 1000)
    data = {}
    for cb, hl in COINS.items():
        bars = candles(f"{cb}-USD", DAYS)
        if len(bars) < 24 * 180:
            print(f"  {cb}: {len(bars)} candles, skipped")
            continue
        flat = sum(bars[i][4] == bars[i - 1][4] for i in range(1, len(bars))) / len(bars)
        if flat > 0.3:
            print(f"  {cb}: {flat*100:.0f}% of candles unchanged, bad data, skipped")
            continue
        rows = funding_history(hl, start_ms)
        fund = {t // 1000 // 3600 * 3600: r for t, r in rows}
        covered = sum(b[0] in fund for b in bars) / len(bars)
        print(f"  {cb}: {len(bars)} candles, funding on {covered*100:.0f}% of hours ({hl})")
        data[cb] = (bars, fund)
    return data


def main() -> None:
    print("Long/short trend rules on perps, 1 h, 1x, Hyperliquid funding and fees")
    data = load()
    if not data:
        print("no data")
        return

    def cost(c, mult=1.0):
        return (PERP_FEE + (SLIP_MAJOR if c in MAJOR else SLIP_ALT)) * mult

    bh_test = []
    for c, (bars, _) in data.items():
        cut = int(len(bars) * TRAIN)
        bh_test.append(bars[-1][4] / bars[cut][4] - 1)
        bh_train = bars[cut][4] / bars[0][4] - 1
        print(f"    {c:6} buy&hold train {bh_train*100:7.1f}%  test {bh_test[-1]*100:7.1f}%")
    print(f"  buy&hold test, equal weight: {statistics.fmean(bh_test)*100:.1f}%")

    summary = []
    for fam, grid in GRIDS.items():
        raw = {(c, p): signal(fam, p, bars) for c, (bars, _) in data.items() for p in grid}
        for mode in MODES:
            best, best_key = None, -1e9
            for p in grid:
                sh = []
                for c, (bars, fund) in data.items():
                    cut = int(len(bars) * TRAIN)
                    pos = apply_mode(raw[(c, p)], mode)
                    sh.append(evaluate(bars, fund, pos, 0, cut, cost(c))["sharpe"])
                key = statistics.median(sh)
                if key > best_key:
                    best, best_key = p, key
            print(f"\n{LABEL[fam]} | mode {mode} | picked {best} "
                  f"(train median Sharpe {best_key:.2f})")
            print(f"  {'coin':6} {'train':>8} {'TEST':>8} {'maxDD':>6} {'trades':>6} {'avg':>6} "
                  f"{'PF':>5} {'half1':>7} {'half2':>7} {'2xcost':>7} {'funding':>8} {'short%':>6}")
            rows = []
            for c, (bars, fund) in data.items():
                cut = int(len(bars) * TRAIN)
                mid = (cut + len(bars)) // 2
                pos = apply_mode(raw[(c, best)], mode)
                tr = evaluate(bars, fund, pos, 0, cut, cost(c))
                t = evaluate(bars, fund, pos, cut, len(bars), cost(c))
                h1 = evaluate(bars, fund, pos, cut, mid, cost(c))
                h2 = evaluate(bars, fund, pos, mid, len(bars), cost(c))
                t2 = evaluate(bars, fund, pos, cut, len(bars), cost(c, 2))
                rows.append((tr["ret"], t["ret"], h1["ret"], h2["ret"], t2["ret"], t["n"],
                             t["sharpe"]))
                print(f"  {c:6} {tr['ret']*100:7.1f}% {t['ret']*100:7.1f}% {t['mdd']*100:5.0f}% "
                      f"{t['n']:6d} {t['avg']*100:5.2f}% {min(t['pf'], 99):5.2f} "
                      f"{h1['ret']*100:6.1f}% {h2['ret']*100:6.1f}% {t2['ret']*100:6.1f}% "
                      f"{-t['fund']*100:7.2f}% {t['short']*100:5.0f}%")
            m = [statistics.fmean(x) for x in zip(*rows)]
            pos_coins = sum(r[1] > 0 for r in rows)
            print(f"  equal-weight: train {m[0]*100:.1f}%  TEST {m[1]*100:.1f}% "
                  f"(halves {m[2]*100:.1f}% / {m[3]*100:.1f}%, 2x cost {m[4]*100:.1f}%), "
                  f"positive on {pos_coins}/{len(rows)} coins, "
                  f"median test Sharpe {statistics.median(r[6] for r in rows):.2f}")
            summary.append((fam, mode, best, m[0], m[1], m[2], m[3], m[4], pos_coins, len(rows),
                            sum(r[5] for r in rows)))

    print("\nSUMMARY (equal-weight returns; train = first 60%, TEST = last 40%)")
    print(f"  {'rule':9} {'mode':5} {'params':10} {'train':>7} {'TEST':>7} {'half1':>7} "
          f"{'half2':>7} {'2xcost':>7} {'coins+':>6} {'trades':>6}")
    for fam, mode, p, tr, te, h1, h2, t2, pc, nc, nt in summary:
        print(f"  {fam:9} {mode:5} {str(p):10} {tr*100:6.1f}% {te*100:6.1f}% {h1*100:6.1f}% "
              f"{h2*100:6.1f}% {t2*100:6.1f}% {pc:3d}/{nc:<2d} {nt:6d}")


if __name__ == "__main__":
    main()
