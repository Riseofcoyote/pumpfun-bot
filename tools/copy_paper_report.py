"""Turn copy_paper.py's events.jsonl into paper PnL for a 0.25 SOL copy of every buy.

Each delay is its own paper account. A copy buys 0.25 SOL of the coin when the wallet
buys, and sells the same share of its holding as the wallet sells. Costs per side: the
DEX fee (copy_wallets.py's numbers), 1% slippage and 0.0008 SOL of network fees. The
"their" column uses the wallet's own fills, which already include the DEX fee. The
"1m" column buys and sells at the open of the next one-minute candle after the
wallet's trade (GeckoTerminal, the coin's most liquid pool): 0 to 60 s late, about 30 s
on average.
Positions still open are valued at the last price seen for the coin, before costs.
"""
import json
import os
import sys
from collections import defaultdict

STAKE = float(os.environ.get("STAKE", "0.25"))
FIXED = 0.0008
SLIP = 0.01
FEE = {"pumpfun": 0.0125, "pumpswap": 0.0125, "other": 0.005}
DELAYS = ["their", "1m"]
NAMES = {"Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q": "Bqj8pSbj",
         "68wNYWFaWijcbKgPdURfDPSZD4kRzNGP7kJopchm2HA4": "68wNYWFa",
         "8KJTD7qM1L2btnjd2mYcnXBXP1AcrnPuw6XZJ3Zh3FxG": "8KJTD7qM",
         "ApEGuiswTn6o6p79AUUbN574GzQaq3biq1is6Lddqq3": "ApEGuisw"}


def price_of(e, d):
    if d == "their":
        return e["their_price"]
    return ((e.get("fills") or {}).get(d) or {}).get("price")


def add_minute_fills(events):
    """Fill e["fills"]["1m"] from one-minute candles. Needs network (GeckoTerminal, DexScreener)."""
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import copy_wallets as cw
    except Exception as ex:
        print(f"no candle prices: {ex}")
        return
    by_mint = defaultdict(list)
    for e in events:
        if not ((e.get("fills") or {}).get("1m") or {}).get("price"):
            by_mint[e["mint"]].append(e)
    if not by_mint:
        return
    pairs = cw.best_pairs(set(by_mint))
    for m, evs in by_mint.items():
        pair = pairs.get(m)
        if not pair:
            continue
        ts = [e["ts"] for e in evs if e.get("ts")]
        if not ts:
            continue
        try:
            rows = cw.candles(pair[0], min(ts) - 120, max(ts) + 180)
        except Exception:
            rows = []
        for e in evs:
            p = cw.next_open(rows, e["ts"]) if rows and e.get("ts") else None
            if p:
                e.setdefault("fills", {})["1m"] = {"price": p, "src": "gt_next_minute_open_usd"}


YOUNG_WALLET = "Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q"
YOUNG_H = 12.0
FORWARD_FROM = int(os.environ.get("FORWARD_FROM", "1797364800"))  # 2026-12-15 20:00 UTC, when the rule was set


def add_pool_created(events):
    """Store the unix time each of Bqj8's coins' main pool opened (DexScreener pairCreatedAt)."""
    need = sorted({e["mint"] for e in events if e["wallet"] == YOUNG_WALLET and "pool_created" not in e})
    if not need:
        return
    try:
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        import copy_wallets as cw
        got = {}
        for i in range(0, len(need), 30):
            d = cw.http("https://api.dexscreener.com/tokens/v1/solana/" + ",".join(need[i:i + 30]), gap=1.0) or []
            for pr in d:
                m = pr["baseToken"]["address"]
                liq = (pr.get("liquidity") or {}).get("usd") or 0
                if m not in got or liq > got[m][0]:
                    got[m] = (liq, (pr.get("pairCreatedAt") or 0) / 1000)
    except Exception as ex:
        print(f"no pool ages: {ex}")
        return
    for e in events:
        if e["wallet"] == YOUNG_WALLET and e["mint"] in got and "pool_created" not in e:
            e["pool_created"] = got[e["mint"]][1]


def young_report(events):
    """Bqj8 copied only on coins whose main pool was under 12 h old at Bqj8's first buy."""
    first, created = {}, {}
    for e in events:
        if e["wallet"] == YOUNG_WALLET and e["side"] == "buy" and e.get("ts"):
            first.setdefault(e["mint"], e["ts"])
            if e.get("pool_created"):
                created[e["mint"]] = e["pool_created"]
    young = {m for m, t in first.items() if created.get(m) and (t - created[m]) / 3600 < YOUNG_H}
    unknown = sum(1 for m in first if not created.get(m))
    print(f"=== UNDER-12H RULE: copy {NAMES[YOUNG_WALLET]} only on coins whose main pool was under "
          f"{YOUNG_H:.0f} h old at its first buy ({len(young)} of {len(first)} coins; {unknown} with no pool age)")
    for label, lo in (("whole test", 0), ("since rule set", FORWARD_FROM)):
        sub = [dict(e, wallet=e["wallet"]) for e in events
               if e["wallet"] == YOUNG_WALLET and e["mint"] in young and first[e["mint"]] >= lo]
        old = [e for e in events
               if e["wallet"] == YOUNG_WALLET and e["mint"] in first and e["mint"] not in young and first[e["mint"]] >= lo]
        for tag, evs in (("<12h", sub), ("12h+", old)):
            for name, d, n, wins, real, n_open, open_val, spent, missed in run(evs) if evs else []:
                if d != "1m":
                    continue
                wr = f"{100 * wins / n:.0f}" if n else "-"
                print(f"  {label:14} {tag:4} 1m: {n:3d} closed, win {wr:>3}%, realized {real:+.3f}, "
                      f"{n_open} open {open_val:+.3f} SOL")


def run(events):
    last_px = defaultdict(dict)  # delay -> mint -> last price (units differ between delays)
    for e in events:
        for d in DELAYS:
            p = price_of(e, d)
            if p:
                last_px[d][e["mint"]] = p
    rows = []
    for w in sorted({e["wallet"] for e in events}):
        evs = [e for e in events if e["wallet"] == w]
        for d in DELAYS:
            hold = defaultdict(float)      # mint -> tokens
            cost = defaultdict(float)      # mint -> SOL spent on the open part
            coin_pnl = defaultdict(float)  # mint -> realized SOL
            closed, missed, spent = set(), 0, 0.0
            for e in evs:
                p = price_of(e, d)
                fee = 0.0 if d == "their" else FEE.get(e.get("dex"), 0.005)
                m = e["mint"]
                if e["side"] == "buy":
                    if not p:
                        missed += 1
                        continue
                    hold[m] += (STAKE - FIXED) / (p * (1 + fee + SLIP))
                    cost[m] += STAKE
                    spent += STAKE
                elif hold[m] > 0 and p:
                    pre = e.get("pre_tokens") or 0.0
                    frac = 1.0 if pre <= 0 else min(1.0, abs(e["tokens"]) / pre)
                    if frac > 0.98:
                        frac = 1.0
                    tok = hold[m] * frac
                    c = cost[m] * frac
                    coin_pnl[m] += tok * p * (1 - fee - SLIP) - FIXED - c
                    hold[m] -= tok
                    cost[m] -= c
                    if hold[m] <= 1e-12:
                        hold[m] = 0.0
                        closed.add(m)
            open_val = sum(hold[m] * last_px[d].get(m, 0) - cost[m] for m in hold if hold[m] > 0)
            n_open = sum(1 for m in hold if hold[m] > 0)
            realized = sum(coin_pnl[m] for m in closed)
            wins = sum(1 for m in closed if coin_pnl[m] > 0)
            rows.append((NAMES.get(w, w[:8]), d, len(closed), wins, realized, n_open, open_val, spent, missed))
    return rows


def main(path="out/events.jsonl"):
    if not os.path.exists(path):
        print("no events yet")
        return
    with open(path) as f:
        events = sorted((json.loads(x) for x in f if x.strip()), key=lambda e: e["slot"])
    if not events:
        print("no events yet")
        return
    if os.environ.get("NO_CANDLES") != "1":
        add_minute_fills(events)
        add_pool_created(events)
        with open(path, "w") as f:  # keep the candle fills so later runs don't fetch them again
            for e in events:
                f.write(json.dumps(e) + "\n")
    buys = sum(1 for e in events if e["side"] == "buy")
    print(f"=== PAPER COPY REPORT: {len(events)} wallet swaps ({buys} buys), "
          f"{events[0]['ts']} to {events[-1]['ts']} (unix), {STAKE} SOL a copy")
    print(f"{'wallet':9} {'delay':5} {'closed':>6} {'win%':>5} {'realized':>9} {'open':>4} {'open pnl':>9} {'spent':>7} {'missed':>6}")
    tot = defaultdict(lambda: [0, 0, 0.0, 0.0])
    for name, d, n, wins, real, n_open, open_val, spent, missed in run(events):
        wr = f"{100 * wins / n:.0f}" if n else "-"
        print(f"{name:9} {d:5} {n:6d} {wr:>5} {real:+9.3f} {n_open:4d} {open_val:+9.3f} {spent:7.2f} {missed:6d}")
        t = tot[d]
        t[0] += n; t[1] += wins; t[2] += real; t[3] += open_val
    for d in DELAYS:
        n, wins, real, ov = tot[d]
        print(f"ALL {d:5}: {n} coins closed, {100 * wins / n if n else 0:.0f}% won, "
              f"realized {real:+.3f} SOL, open {ov:+.3f} SOL")
    young_report(events)
    print("=== END REPORT")


if __name__ == "__main__":
    main(*sys.argv[1:])
