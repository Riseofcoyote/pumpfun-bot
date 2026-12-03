"""Backtest two non-meme avenues on public history (paper research, no wallet).

Test 1, funding carry: hold the coin spot and short the same amount on
Hyperliquid's perp, so price moves cancel and the position collects the hourly
funding shorts are paid (or pays it when funding turns negative). A coin is
held only while its trailing average funding is above an entry rate and dropped
below an exit rate; each switch pays both legs' costs. Rates in APR.

Test 2, liquid majors: trend and dip rules on 1 h candles of large coins, where
a round trip costs ~0.3% instead of a memecoin's 2-4%. Long or cash only.

Both pick parameters on the first 60% of the history (judged by the median coin,
so one lucky coin cannot choose them) and report the last 40% untouched.
Survivorship caveat: the coin lists are coins that exist and are liquid today.

Run from the repo root: python -u tools/carry_majors_backtest.py
"""

import json
import math
import statistics
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

HL = "https://api.hyperliquid.xyz/info"
CB = "https://api.exchange.coinbase.com/products/{p}/candles"
DAYS = 730
TRAIN = 0.6
H_PER_YEAR = 8760

# Perp short leg: Hyperliquid taker fee per side.
PERP_FEE = 0.00045
# Spot leg per side (swap fee + slippage at a few SOL); alts cost more.
SPOT_COST = {"BTC": 0.001, "ETH": 0.001, "SOL": 0.001}
SPOT_COST_ALT = 0.002
# Capital per unit of notional: the spot itself plus perp margin at 2x.
CAPITAL_PER_NOTIONAL = 1.5

CARRY_COINS = ["BTC", "ETH", "SOL", "HYPE", "JUP", "WIF", "kBONK", "POPCAT",
               "PENGU", "TRUMP", "FARTCOIN", "PUMP"]
MAJORS = ["BTC", "ETH", "SOL", "BONK", "WIF", "JUP", "PENGU", "TRUMP", "POPCAT"]


def post(url: str, body: dict, tries: int = 4):
    data = json.dumps(body).encode()
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data, {"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            if i == tries - 1:
                print(f"  POST failed {body.get('type')} {body.get('coin')}: {e!r}")
                return None
            time.sleep(2 * (i + 1))


def get(url: str, tries: int = 4):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "research"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code in (400, 404):
                return None
            if i == tries - 1:
                return None
            time.sleep(2 * (i + 1))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            if i == tries - 1:
                return None
            time.sleep(2 * (i + 1))


def funding_history(coin: str, start_ms: int) -> list[tuple[int, float]]:
    """Hourly (time_ms, rate) rows; rate is per hour, positive pays shorts."""
    out: list[tuple[int, float]] = []
    t = start_ms
    while True:
        rows = post(HL, {"type": "fundingHistory", "coin": coin, "startTime": t})
        if not rows:
            break
        out += [(int(r["time"]), float(r["fundingRate"])) for r in rows]
        nt = int(rows[-1]["time"]) + 1
        if len(rows) < 500 or nt <= t:
            break
        t = nt
        time.sleep(0.25)
    seen, uniq = set(), []
    for row in out:
        if row[0] not in seen:
            seen.add(row[0])
            uniq.append(row)
    return uniq


def spot_cost(coin: str) -> float:
    return SPOT_COST.get(coin, SPOT_COST_ALT)


def run_carry(rates: list[float], look: int, enter: float, exit_: float, cost: float):
    """Net return per unit notional, hours held, switches. enter/exit are APRs."""
    pnl, held, switches, on = 0.0, 0, 0, False
    window = 0.0
    for i, r in enumerate(rates):
        if on:
            pnl += r
            held += 1
        window += r
        if i >= look:
            window -= rates[i - look]
        if i + 1 < look:
            continue
        apr = window / look * H_PER_YEAR
        if not on and apr > enter:
            on, switches = True, switches + 1
            pnl -= cost
        elif on and apr < exit_:
            on, switches = False, switches + 1
            pnl -= cost
    if on:
        pnl -= cost
    return pnl, held, switches


def test_carry() -> None:
    print("=" * 70)
    print("TEST 1: funding carry (long spot + short Hyperliquid perp)")
    print("=" * 70)
    start = int((time.time() - DAYS * 86400) * 1000)
    data = {}
    for c in CARRY_COINS:
        rows = funding_history(c, start)
        if len(rows) < 24 * 60:
            print(f"  {c}: only {len(rows)} hours of funding, skipped")
            continue
        data[c] = [r for _, r in rows]
        first = datetime.fromtimestamp(rows[0][0] / 1000, timezone.utc).date()
        print(f"  {c}: {len(rows)} hours from {first}")
    if not data:
        print("no funding data")
        return

    print("\nRaw funding, APR paid to shorts (mean of hourly rates x 8760):")
    print(f"  {'coin':9} {'all':>7} {'last90d':>8} {'last30d':>8} {'last7d':>7} {'%hours>0':>9}")
    for c, rs in data.items():
        def apr(xs):
            return statistics.fmean(xs) * H_PER_YEAR * 100 if xs else float("nan")
        pos = sum(r > 0 for r in rs) / len(rs) * 100
        print(f"  {c:9} {apr(rs):6.1f}% {apr(rs[-2160:]):7.1f}% {apr(rs[-720:]):7.1f}% "
              f"{apr(rs[-168:]):6.1f}% {pos:8.0f}%")

    grid = [(look, en, ex) for look in (24, 72, 168)
            for en in (0.05, 0.10, 0.20, 0.40)
            for ex in (0.0, en / 2)]
    splits = {c: int(len(rs) * TRAIN) for c, rs in data.items()}

    def score(c, rs, p):
        cost = spot_cost(c) + PERP_FEE  # one switch trades one side of both legs
        pnl, held, sw = run_carry(rs, *p, cost)
        years = len(rs) / H_PER_YEAR
        return pnl / years, held / len(rs), sw

    best, best_key = None, -1e9
    for p in grid:
        aprs = [score(c, rs[: splits[c]], p)[0] for c, rs in data.items()]
        key = statistics.median(aprs)
        if key > best_key:
            best, best_key = p, key
    print(f"\nRule picked on the first 60%: trailing {best[0]} h average funding, "
          f"enter above {best[1]*100:.0f}% APR, exit below {best[2]*100:.0f}% APR")

    def table(label, sl):
        print(f"\n{label}: net APR per unit hedged notional / on capital (x1/{CAPITAL_PER_NOTIONAL}), "
              "time in position, switches")
        tot = []
        for c, rs in data.items():
            seg = sl(c, rs)
            if len(seg) < 24 * 14:
                continue
            a, frac, sw = score(c, seg, best)
            al, _, _ = score(c, seg, (1, -1e9, -2e9))  # always on, one entry + exit
            tot.append(a)
            print(f"  {c:9} rule {a*100:6.1f}% / {a/CAPITAL_PER_NOTIONAL*100:5.1f}%  "
                  f"in {frac*100:3.0f}%  switches {sw:3d}   always-on {al*100:6.1f}%")
        if tot:
            m = statistics.fmean(tot)
            print(f"  equal-weight portfolio: {m*100:.1f}% on notional, "
                  f"{m/CAPITAL_PER_NOTIONAL*100:.1f}% on capital")

    table("Train (first 60%)", lambda c, rs: rs[: splits[c]])
    table("TEST (last 40%, untouched)", lambda c, rs: rs[splits[c]:])
    halves = {c: (len(rs) - splits[c]) // 2 for c, rs in data.items()}
    table("Test, first half", lambda c, rs: rs[splits[c]: splits[c] + halves[c]])
    table("Test, second half", lambda c, rs: rs[splits[c] + halves[c]:])
    print("\nNot modelled: the spot and perp prices drifting apart between entry and exit"
          " (usually <0.1% on majors), perp liquidation if the coin spikes against the"
          " short margin, and Hyperliquid or bridge risk.")


def candles(product: str, days: int) -> list[tuple[int, float, float, float, float]]:
    """1 h (t, open, high, low, close), oldest first, from Coinbase."""
    end = int(time.time()) // 3600 * 3600
    start = end - days * 86400
    out = {}
    t = start
    while t < end:
        e = min(t + 300 * 3600, end)
        s_iso = datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        e_iso = datetime.fromtimestamp(e, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = get(CB.format(p=product) + f"?granularity=3600&start={s_iso}&end={e_iso}")
        if rows is None and not out:
            return []
        for r in rows or []:
            out[int(r[0])] = (int(r[0]), float(r[3]), float(r[2]), float(r[1]), float(r[4]))
        t = e
        time.sleep(0.12)
    return [out[k] for k in sorted(out)]


def sma(xs, n, i):
    return sum(xs[i - n + 1: i + 1]) / n


def rsi2(closes):
    out = [50.0] * len(closes)
    up = dn = 0.0
    a = 1 / 2
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        up = (1 - a) * up + a * max(d, 0)
        dn = (1 - a) * dn + a * max(-d, 0)
        out[i] = 100.0 if dn == 0 else 100 - 100 / (1 + up / dn)
    return out


def ema(xs, n):
    k, out, e = 2 / (n + 1), [], xs[0]
    for x in xs:
        e = x * k + e * (1 - k)
        out.append(e)
    return out


def positions(fam: str, p: tuple, bars) -> list[int]:
    """1 = long for the next bar, 0 = cash; decided at each bar's close."""
    c = [b[4] for b in bars]
    hi = [b[2] for b in bars]
    lo = [b[3] for b in bars]
    n = len(c)
    pos = [0] * n
    if fam == "ema":
        f, s = ema(c, p[0]), ema(c, p[1])
        for i in range(p[1], n):
            pos[i] = 1 if f[i] > s[i] else 0
    elif fam == "donchian":
        up, dn = p
        on = 0
        for i in range(max(up, dn), n):
            if not on and c[i] > max(hi[i - up: i]):
                on = 1
            elif on and c[i] < min(lo[i - dn: i]):
                on = 0
            pos[i] = on
    elif fam == "tsmom":
        for i in range(p[0], n):
            pos[i] = 1 if c[i] > c[i - p[0]] else 0
    elif fam == "rsi2":
        th, trend, max_hold = p
        r = rsi2(c)
        on, since = 0, 0
        start = max(trend, 5)
        for i in range(start, n):
            if on:
                since += 1
                if c[i] > sma(c, 5, i) or since >= max_hold:
                    on = 0
            elif r[i] < th and (trend == 0 or c[i] > sma(c, trend, i)):
                on, since = 1, 0
            pos[i] = on
    return pos


def evaluate(bars, pos, lo: int, hi: int, cost: float) -> dict:
    """Equity over bars[lo:hi], long the bar after pos=1 (close to close)."""
    eq, peak, mdd, trades, cur, rets = 1.0, 1.0, 0.0, [], None, []
    prev = 0
    for i in range(lo, hi - 1):
        want = pos[i]
        if want != prev:
            eq *= 1 - cost
            if want:
                cur = eq
            elif cur is not None:
                trades.append(eq / cur - 1)
                cur = None
            prev = want
        r = bars[i + 1][4] / bars[i][4] - 1 if prev else 0.0
        eq *= 1 + r
        rets.append(r)
        peak = max(peak, eq)
        mdd = max(mdd, 1 - eq / peak)
    if prev and cur is not None:
        eq *= 1 - cost
        trades.append(eq / cur - 1)
    bh = bars[hi - 1][4] / bars[lo][4] - 1
    years = (hi - lo) / H_PER_YEAR
    wins = sum(t for t in trades if t > 0)
    losses = -sum(t for t in trades if t < 0)
    sd = statistics.pstdev(rets) if len(rets) > 1 else 0
    return {
        "ret": eq - 1, "bh": bh, "mdd": mdd, "n": len(trades),
        "avg": statistics.fmean(trades) if trades else 0.0,
        "pf": wins / losses if losses else float("inf"),
        "sharpe": statistics.fmean(rets) / sd * math.sqrt(H_PER_YEAR) if sd else 0.0,
        "cagr": (eq ** (1 / years) - 1) if eq > 0 and years > 0 else -1.0,
    }


GRIDS = {
    "ema": [(f, s) for f in (12, 24, 48) for s in (72, 168, 336) if f < s],
    "donchian": [(u, d) for u in (24, 72, 168) for d in (12, 48, 96)],
    "tsmom": [(n,) for n in (72, 168, 336, 720)],
    "rsi2": [(th, tr, mh) for th in (5, 10, 20) for tr in (0, 200, 500) for mh in (24, 72)],
}
LABEL = {
    "ema": "trend: fast EMA over slow EMA (fast h, slow h)",
    "donchian": "breakout: close over n-h high, out under m-h low",
    "tsmom": "momentum: long while up over the last n h",
    "rsi2": "dip: 2-bar RSI under th (above trend SMA), out over SMA5 or max hold",
}


def test_majors() -> None:
    print("\n" + "=" * 70)
    print("TEST 2: trend / dip rules on liquid majors, 1 h candles (Coinbase)")
    print("=" * 70)
    data = {}
    for c in MAJORS:
        bars = candles(f"{c}-USD", DAYS)
        if len(bars) < 24 * 120:
            print(f"  {c}: {len(bars)} candles, skipped")
            continue
        data[c] = bars
        first = datetime.fromtimestamp(bars[0][0], timezone.utc).date()
        print(f"  {c}: {len(bars)} candles from {first}")
    if not data:
        print("no candle data")
        return

    def cost_of(c, mult=1.0):
        return (SPOT_COST.get(c, SPOT_COST_ALT) + 0.0005) * mult

    for fam, grid in GRIDS.items():
        best, best_key = None, -1e9
        for p in grid:
            outs = []
            for c, bars in data.items():
                cut = int(len(bars) * TRAIN)
                pos = positions(fam, p, bars)
                outs.append(evaluate(bars, pos, 0, cut, cost_of(c))["sharpe"])
            key = statistics.median(outs)
            if key > best_key:
                best, best_key = p, key
        print(f"\n{LABEL[fam]}; picked on train: {best}")
        print(f"  {'coin':6} {'test ret':>9} {'buy&hold':>9} {'maxDD':>6} {'trades':>6} "
              f"{'avg':>6} {'PF':>5} {'half1':>7} {'half2':>7} {'2x cost':>8}")
        agg = []
        for c, bars in data.items():
            cut = int(len(bars) * TRAIN)
            mid = (cut + len(bars)) // 2
            pos = positions(fam, best, bars)
            r = evaluate(bars, pos, cut, len(bars), cost_of(c))
            h1 = evaluate(bars, pos, cut, mid, cost_of(c))
            h2 = evaluate(bars, pos, mid, len(bars), cost_of(c))
            r2 = evaluate(bars, pos, cut, len(bars), cost_of(c, 2))
            agg.append((r["ret"], r["bh"], r2["ret"]))
            print(f"  {c:6} {r['ret']*100:8.1f}% {r['bh']*100:8.1f}% {r['mdd']*100:5.0f}% "
                  f"{r['n']:6d} {r['avg']*100:5.2f}% {min(r['pf'], 99):5.2f} "
                  f"{h1['ret']*100:6.1f}% {h2['ret']*100:6.1f}% {r2['ret']*100:7.1f}%")
        m = [statistics.fmean(x) for x in zip(*agg)]
        beat = sum(a > b for a, b, _ in agg)
        print(f"  equal-weight: rule {m[0]*100:.1f}% vs buy&hold {m[1]*100:.1f}% "
              f"(2x cost {m[2]*100:.1f}%); rule beat holding on {beat}/{len(agg)} coins")


if __name__ == "__main__":
    test_carry()
    test_majors()
