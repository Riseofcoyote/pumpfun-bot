"""Dec 15: what do Bqj8's winning coins share at the moment it buys, and would a filter help?

Read-only: public RPC, DexScreener and GeckoTerminal. No wallet, nothing signed.

For every coin a copy wallet bought in the paper-copy events (prev/events.jsonl):
- features at its first buy, from one-minute candles of the coin's main pool (24 h before
  to 8 h after): market cap, pool age, price change over 5 m / 15 m / 1 h / 4 h / 24 h,
  distance from the 24 h high and low, volume in the last hour against the 24 h pace,
  volatility, hour of day, and whether the early-buyer group bought in the minutes before
  (paper-copy events for 3CV2, older coins from tools/data/bqj8_coin_links_dec14.json)
- outcome: a 0.25 SOL copy one minute late (next one-minute open after each of its buys
  and sells, selling the same share it sells), costs as in copy_paper_report.py, plus the
  wallet's own SOL in and out
Then: quartile tables per feature, and every one- and two-feature filter scored on the
first half of the coins (by time) and checked on the second half.
"""
import json
import math
import os
import statistics
import sys
import time
from collections import defaultdict
from itertools import combinations

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw  # noqa: E402

T0 = time.time()
DEADLINE = 95 * 60
WALLET = os.environ.get("WALLET", "Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q")
GROUP = {"3CV2e8g8AgakoGxiFShbDoom1Eci3Vhiu6mAqiuxPoT6", "9shBHjviUuynNdSS7Rks6jzqBYqB4aoGkAVU1gJpBkqt",
         "DS3zXctx6KJdajUSLmdTsaG5wdF87wokWxqTowMkFvyW", "9fcMp3GNGnd3qTn4krE399UYEsUNfkVsXQvo8np47NGW",
         "3AoQmpHaVTV3tcZqWAFrYgtCPqkMkdgxib9MjtvDRsom", "DZcyYa9aPRFnbkDPn3HYvfpiRH9GBz3EjTB5fLjk8Vge"}
STAKE, FIXED, SLIP = 0.25, 0.0008, 0.01
FEE = {"pumpfun": 0.0125, "pumpswap": 0.0125}


def load():
    ev = [json.loads(x) for x in open("prev/events.jsonl") if x.strip()]
    ev.sort(key=lambda e: e["slot"])
    mine = defaultdict(list)
    group_buys = defaultdict(list)
    for e in ev:
        if e["wallet"] == WALLET:
            mine[e["mint"]].append(e)
        elif e["wallet"] in GROUP and e["side"] == "buy":
            group_buys[e["mint"]].append(e["ts"])
    old = {}
    try:
        for c in json.load(open(os.path.join(os.path.dirname(__file__), "data", "bqj8_coin_links_dec14.json"))):
            old[c["mint"]] = c
    except Exception:  # noqa: BLE001
        pass
    print(f"events {len(ev)}; {WALLET[:8]} traded {len(mine)} coins")
    return mine, group_buys, old


def dex_info(mints):
    out = {}
    mints = list(mints)
    for i in range(0, len(mints), 30):
        d = cw.http("https://api.dexscreener.com/tokens/v1/solana/" + ",".join(mints[i:i + 30]), gap=1.0) or []
        for p in d:
            m = p["baseToken"]["address"]
            liq = (p.get("liquidity") or {}).get("usd") or 0
            if m not in out or liq > out[m]["liq"]:
                out[m] = {"pair": p["pairAddress"], "dex": p.get("dexId"), "liq": liq,
                          "created": (p.get("pairCreatedAt") or 0) / 1000}
    return out


def close_at(rows, t):
    """Close of the last candle that starts before t."""
    best = None
    for r in rows:
        if r[0] + 60 <= t:
            best = r[4]
        else:
            break
    return best


def features(rows, t0, created, mcap):
    pre = [r for r in rows if r[0] + 60 <= t0]
    if len(pre) < 5:
        return None
    px = pre[-1][4]
    f = {"mcap": mcap, "age_h": (t0 - created) / 3600 if created else None, "hour": time.gmtime(t0).tm_hour}
    for name, sec in (("r5m", 300), ("r15m", 900), ("r1h", 3600), ("r4h", 14400), ("r24h", 86400)):
        p = close_at(rows, t0 - sec)
        f[name] = (px / p - 1) if p else None
    day = [r for r in pre if r[0] >= t0 - 86400]
    hi, lo = max(r[2] for r in day), min(r[3] for r in day)
    f["off_hi"] = px / hi - 1 if hi else None
    f["range_pos"] = (px - lo) / (hi - lo) if hi > lo else None
    v1 = sum(r[5] for r in pre if r[0] >= t0 - 3600)
    v24 = sum(r[5] for r in day)
    f["vol1h"] = v1
    f["vol24h"] = v24
    f["vol_surge"] = v1 / (v24 / 24) if v24 else None
    f["active_min_1h"] = sum(1 for r in pre if r[0] >= t0 - 3600 and r[5] > 0)
    last = [r for r in pre if r[0] >= t0 - 3600]
    rets = [math.log(b[4] / a[4]) for a, b in zip(last, last[1:]) if a[4] > 0 and b[4] > 0]
    f["vola1h"] = statistics.pstdev(rets) if len(rets) > 5 else None
    return f


def forward(rows, t0):
    p0 = cw.next_open(rows, t0)
    if not p0:
        return {}
    out = {}
    for name, sec in (("f15m", 900), ("f1h", 3600), ("f2h", 7200), ("f6h", 21600)):
        p = close_at(rows, t0 + sec)
        out[name] = p / p0 - 1 if p else None
    win = [r for r in rows if t0 <= r[0] <= t0 + 3600]
    if win:
        out["max1h"] = max(r[2] for r in win) / p0 - 1
        out["min1h"] = min(r[3] for r in win) / p0 - 1
    return out


def copy_pnl(evs, rows):
    """0.25 SOL a buy, one minute late; returns (pnl SOL, spent, closed?)."""
    tok = cost = pnl = spent = 0.0
    for e in evs:
        fee = FEE.get(e.get("dex"), 0.005)
        p = cw.next_open(rows, e["ts"]) if e.get("ts") else None
        if not p:
            continue
        if e["side"] == "buy":
            tok += (STAKE - FIXED) / (p * (1 + fee + SLIP))
            cost += STAKE
            spent += STAKE
        elif tok > 0:
            pre = e.get("pre_tokens") or 0
            frac = 1.0 if pre <= 0 else min(1.0, abs(e["tokens"]) / pre)
            if frac > 0.98:
                frac = 1.0
            t, c = tok * frac, cost * frac
            pnl += t * p * (1 - fee - SLIP) - FIXED - c
            tok -= t
            cost -= c
    closed = tok <= 1e-12
    if not closed and rows:
        pnl += tok * rows[-1][4] - cost
    return pnl, spent, closed


SOLUSD = 130.0


def main():
    global SOLUSD
    try:
        SOLUSD = cw.sol_usd()
    except Exception:  # noqa: BLE001
        pass
    print(f"SOL/USD {SOLUSD:.2f} (today's price, used for market cap in dollars)")
    mine, group_buys, old = load()
    info = dex_info(mine)
    coins = []
    for k, (m, evs) in enumerate(sorted(mine.items(), key=lambda kv: kv[1][0]["ts"])):
        if time.time() - T0 > DEADLINE:
            print("deadline at coin", k)
            break
        buys = [e for e in evs if e["side"] == "buy"]
        if not buys or m not in info:
            continue
        t0 = buys[0]["ts"]
        last_t = evs[-1]["ts"]
        rows = cw.candles(info[m]["pair"], t0 - 86400 - 120, max(t0 + 8 * 3600, last_t + 300))
        if not rows:
            continue
        mcap = buys[0]["their_price"] * 1e9 if buys[0].get("their_price") else None
        f = features(rows, t0, info[m]["created"], mcap)
        if not f:
            continue
        g_before = [t for t in group_buys.get(m, []) if t0 - 600 <= t <= t0]
        o = old.get(m) or {}
        g_old = sum(1 for b in (o.get("before") or []) if isinstance(b, list) and len(b) >= 4
                    and b[0] in GROUP and b[1] == "buy" and (b[3] or 0) <= 600)
        f["mcap_usd"] = mcap * SOLUSD if mcap else None
        f["group_first"] = 1 if (g_before or g_old) else 0
        f["dex"] = evs[0].get("dex")
        f["n_buys"] = len(buys)
        own_in = -sum(e["sol"] for e in buys)
        own_out = sum(e["sol"] for e in evs if e["side"] == "sell")
        pnl, spent, closed = copy_pnl(evs, rows)
        c = {"mint": m, "t0": t0, "f": f, "fwd": forward(rows, t0), "copy_pnl": round(pnl, 4),
             "copy_ret": round(pnl / spent, 4) if spent else None, "closed": closed,
             "own_ret": round(own_out / own_in - 1, 4) if own_in > 0 and closed else None,
             "hold_min": round((last_t - t0) / 60, 1)}
        coins.append(c)
        print("COIN " + json.dumps(c), flush=True)
    analyse(coins)
    print(f"done in {(time.time() - T0) / 60:.1f} min")


def summary(cs):
    n = len(cs)
    if not n:
        return "n=0"
    pnl = sum(c["copy_pnl"] for c in cs)
    wins = sum(1 for c in cs if c["copy_pnl"] > 0)
    return f"n={n:3d} win {100 * wins / n:3.0f}%  copy {pnl:+7.3f} SOL  per coin {pnl / n:+.4f}"


FEATS = ["mcap", "mcap_usd", "vol24h", "age_h", "r5m", "r15m", "r1h", "r4h", "r24h", "off_hi", "range_pos", "vol1h", "vol_surge",
         "active_min_1h", "vola1h", "hour", "n_buys", "group_first"]


def analyse(coins):
    cs = [c for c in coins if c["copy_ret"] is not None]
    print(f"\n=== ANALYSIS: {len(cs)} coins with a copy result; ALL {summary(cs)}")
    print(f"closed {sum(1 for c in cs if c['closed'])}, still open {sum(1 for c in cs if not c['closed'])}")
    w = [c for c in cs if c["copy_pnl"] > 0]
    l = [c for c in cs if c["copy_pnl"] <= 0]
    print("\nMEDIANS winners vs losers")
    for k in FEATS:
        a = [c["f"][k] for c in w if c["f"].get(k) is not None]
        b = [c["f"][k] for c in l if c["f"].get(k) is not None]
        if a and b:
            print(f"  {k:14} win {statistics.median(a):12.4g}   lose {statistics.median(b):12.4g}")
    print("\nQUARTILES (copy one minute late)")
    cuts = {}
    for k in FEATS:
        vals = sorted(c["f"][k] for c in cs if c["f"].get(k) is not None)
        if len(vals) < 20 or k in ("group_first",):
            continue
        q = [vals[int(len(vals) * i / 4)] for i in (1, 2, 3)]
        cuts[k] = q
        print(f"  {k}: cuts {[round(x, 4) for x in q]}")
        bounds = [-math.inf] + q + [math.inf]
        for i in range(4):
            sub = [c for c in cs if c["f"].get(k) is not None and bounds[i] <= c["f"][k] < bounds[i + 1]]
            print(f"     Q{i + 1} {summary(sub)}")
    for v in (0, 1):
        print(f"  group_first={v}: {summary([c for c in cs if c['f'].get('group_first') == v])}")
    for d in sorted({c['f'].get('dex') for c in cs}, key=str):
        print(f"  dex={d}: {summary([c for c in cs if c['f'].get('dex') == d])}")

    # Rock's rule (Dec 15): 12+ hours old, $10k to $300k market cap, low volume
    v24 = sorted(c["f"]["vol24h"] for c in cs if c["f"].get("vol24h") is not None)
    v1 = sorted(c["f"]["vol1h"] for c in cs if c["f"].get("vol1h") is not None)
    med24, med1 = v24[len(v24) // 2], v1[len(v1) // 2]
    def rock(c, vol=None):
        f = c["f"]
        ok = (f.get("age_h") or 0) >= 12 and f.get("mcap_usd") is not None and 10000 <= f["mcap_usd"] <= 300000
        if vol == "24h":
            ok = ok and (f.get("vol24h") or 0) < med24
        if vol == "1h":
            ok = ok and (f.get("vol1h") or 0) < med1
        return ok
    print(f"\nROCK'S RULE (median 24h volume ${med24:,.0f}, median 1h volume ${med1:,.0f})")
    print(f"  12h+ and $10k-$300k:                 {summary([c for c in cs if rock(c)])}")
    print(f"  ... and 24h volume under median:      {summary([c for c in cs if rock(c, '24h')])}")
    print(f"  ... and 1h volume under median:       {summary([c for c in cs if rock(c, '1h')])}")
    print(f"  coins outside 12h+ and $10k-$300k:    {summary([c for c in cs if not rock(c)])}")
    ages = sorted(c["f"]["age_h"] for c in cs if c["f"].get("age_h") is not None)
    mc = sorted(c["f"]["mcap_usd"] for c in cs if c["f"].get("mcap_usd") is not None)
    if ages and mc:
        print(f"  share 12h+ old: {100 * sum(1 for a in ages if a >= 12) / len(ages):.0f}%; "
              f"share $10k-$300k: {100 * sum(1 for m in mc if 10000 <= m <= 300000) / len(mc):.0f}%; "
              f"age p10/p50/p90 {ages[len(ages) // 10]:.1f}/{ages[len(ages) // 2]:.1f}/{ages[len(ages) * 9 // 10]:.1f} h; "
              f"mcap p10/p50/p90 ${mc[len(mc) // 10]:,.0f}/${mc[len(mc) // 2]:,.0f}/${mc[len(mc) * 9 // 10]:,.0f}")

    # filters: train on first half by time, test on second half
    cs.sort(key=lambda c: c["t0"])
    half = len(cs) // 2
    train, test = cs[:half], cs[half:]
    rules = []
    for k, q in cuts.items():
        if k == "n_buys":
            continue  # not known when it buys
        for x in q:
            rules.append(((k, ">=", x),))
            rules.append(((k, "<", x),))
    rules.append((("group_first", ">=", 1),))
    rules.append((("group_first", "<", 1),))
    singles = list(rules)
    for a, b in combinations(singles, 2):
        if a[0][0] != b[0][0]:
            rules.append(a + b)

    def keep(c, rule):
        for k, op, x in rule:
            v = c["f"].get(k)
            if v is None:
                return False
            if op == ">=" and not v >= x:
                return False
            if op == "<" and not v < x:
                return False
        return True

    base_tr = sum(c["copy_pnl"] for c in train)
    base_te = sum(c["copy_pnl"] for c in test)
    print(f"\nFILTERS: train first {len(train)} coins (copy {base_tr:+.3f}), test last {len(test)} (copy {base_te:+.3f})")
    scored = []
    for r in rules:
        tr = [c for c in train if keep(c, r)]
        if len(tr) < max(10, len(train) * 0.3):
            continue
        te = [c for c in test if keep(c, r)]
        scored.append((sum(c["copy_pnl"] for c in tr), r, tr, te))
    scored.sort(key=lambda s: -s[0])

    def fmt(r):
        return " and ".join(f"{k} {op} {x:.4g}" for k, op, x in r)
    print("top 20 by train profit, with how they did on the later coins:")
    for s, r, tr, te in scored[:20]:
        print(f"  {fmt(r):60} TRAIN {summary(tr)} | TEST {summary(te)}")
    good = [x for x in scored if sum(c["copy_pnl"] for c in x[3]) > base_te and x[0] > base_tr]
    print(f"\nfilters that beat copying everything on both halves: {len(good)} of {len(scored)}")
    for s, r, tr, te in sorted(good, key=lambda x: -sum(c['copy_pnl'] for c in x[3]))[:15]:
        print(f"  {fmt(r):60} TRAIN {summary(tr)} | TEST {summary(te)}")


if __name__ == "__main__":
    main()
