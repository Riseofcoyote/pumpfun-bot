"""Dec 11: collect a few hundred Solana traders from today's busiest coins, then prefilter
by Rock's limits before the copy-trade grader. Read-only, free public data only.

1. Pools: GeckoTerminal Solana trending pools and top 24h-volume pools.
2. Traders: the last 300 trades of each pool (GeckoTerminal), by signer.
3. Keep wallets seen buying and selling, in 2+ pools, with a typical buy of 0.1-1.5 SOL.
4. Prefilter: SOL balance 10+ (getBalance) and under 100 transactions a day (signature list).
Prints the survivors as one JSON line starting SURVIVORS.
"""
import json
import os
import sys
import time
from collections import defaultdict
from statistics import median

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw  # noqa: E402

GT = cw.GT
MAX_CAND = int(os.environ.get("MAX_CAND", "450"))


def gt(path):
    return cw.http(GT + path, gap=2.3) or {}


solusd = cw.sol_usd()
pools = {}
for page in (1, 2, 3, 4, 5):
    for path in (f"/trending_pools?page={page}", f"/pools?page={page}&sort=h24_volume_usd_desc"):
        for p in gt(path).get("data") or []:
            a = p["attributes"]
            if float(a.get("reserve_in_usd") or 0) < 20000:
                continue
            pools[a["address"]] = a.get("name")
print(f"{len(pools)} pools (liquidity $20k+)", flush=True)

seen = defaultdict(lambda: {"pools": set(), "buys": [], "sells": 0})
for i, addr in enumerate(pools):
    for t in (gt(f"/pools/{addr}/trades").get("data") or []):
        a = t["attributes"]
        w = a.get("tx_from_address")
        if not w:
            continue
        s = seen[w]
        s["pools"].add(addr)
        sol = float(a.get("volume_in_usd") or 0) / solusd
        if a.get("kind") == "buy":
            s["buys"].append(sol)
        else:
            s["sells"] += 1
    if i % 25 == 0:
        print(f"  {i}/{len(pools)} pools read, {len(seen)} wallets", flush=True)

cand = []
for w, s in seen.items():
    if len(s["pools"]) < 2 or not s["buys"] or not s["sells"]:
        continue
    m = median(s["buys"])
    if 0.1 <= m <= 1.5:
        cand.append((len(s["pools"]), len(s["buys"]) + s["sells"], m, w))
cand.sort(reverse=True)
print(f"{len(seen)} wallets seen; {len(cand)} trade 2+ coins both ways with 0.1-1.5 SOL buys", flush=True)
cand = cand[:MAX_CAND]

body = lambda m, p: json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode()  # noqa: E731
surv, drop = [], defaultdict(int)
t0 = time.time()
for n, (npools, ntr, m, w) in enumerate(cand):
    bal = ((cw.http(cw.RPC, body("getBalance", [w]), 0.1, tries=3) or {}).get("result") or {}).get("value")
    if bal is None:
        drop["no balance read"] += 1
        continue
    bal /= 1e9
    if bal < 10:
        drop["under 10 SOL"] += 1
        continue
    sigs = cw.rpc("getSignaturesForAddress", [w, {"limit": 1000}]) or []
    if len(sigs) < 20:
        drop["too few tx"] += 1
        continue
    span_d = max((sigs[0]["blockTime"] - sigs[-1]["blockTime"]) / 86400, 1 / 24)
    per_day = len(sigs) / max(span_d, 1.0) if len(sigs) < 1000 else len(sigs) / span_d
    if per_day >= 100:
        drop["100+ tx a day"] += 1
        continue
    surv.append({"wallet": w, "sol": round(bal, 1), "tx_day": round(per_day, 1), "coins_seen": npools,
                 "median_buy_sol": round(m, 2)})
    if n % 25 == 0:
        print(f"  {n}/{len(cand)} prefiltered, {len(surv)} pass, {int(time.time() - t0)} s", flush=True)
print("dropped:", dict(drop), flush=True)
surv.sort(key=lambda s: (-s["coins_seen"], s["tx_day"]))
print(f"{len(surv)} pass 10+ SOL and under 100 tx a day", flush=True)
for s in surv:
    print("  ", s)
print("SURVIVORS " + json.dumps(surv), flush=True)
