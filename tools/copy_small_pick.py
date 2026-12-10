"""Copy-trade study (Dec 10, Rock's filters): pick small-ticket wallets worth scoring.

Read-only, paper only. Takes trending and top-volume SOL-quoted meme pools on
GeckoTerminal, reads each pool's recent trades, and keeps wallets whose buys are
0.1-0.5 SOL on 2+ coins (or 3+ such buys). Then keeps only wallets holding at
least 10 SOL (getBalance) and with no more than 150 transactions in the last
24 hours (about 100 trades a day). Prints the survivors as JSON between markers
for copy_month.py to score on 30 days.
"""
import json
import os
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_pick_lib as gl  # noqa: E402
import copy_wallets as cw  # noqa: E402

WSOL = cw.WSOL
NOT_MEME = {"PUMP", "BP", "USDC", "USDT", "JUP", "JTO", "RAY", "BONK", "WIF", "TRUMP", "ORCA", "PYTH", "SOL"}
MIN_BAL, MAX_TX24 = 10.0, 150

pools = {}
for kind, pages in (("trending_pools?", (1, 2, 3)), ("pools?sort=h24_volume_usd_desc&", (1, 2, 3))):
    for page in pages:
        d = gl.get(f"{cw.GT}/{kind}page={page}&include=base_token")
        for p in (d or {}).get("data", []):
            a = p["attributes"]
            quote = p["relationships"]["quote_token"]["data"]["id"].split("_", 1)[1]
            base = p["relationships"]["base_token"]["data"]["id"].split("_", 1)[1]
            sym = a["name"].split(" / ")[0].strip()
            fdv = float(a.get("fdv_usd") or 0)
            if quote != WSOL or sym.upper() in NOT_MEME or fdv > 500e6 or fdv < 20e3 or base in {x["mint"] for x in pools.values()}:
                continue
            pools[a["address"]] = {"sym": sym, "mint": base, "fdv": fdv}
print(f"{len(pools)} meme pools ({time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())})")

small = defaultdict(lambda: {"buys": [], "coins": set()})
for pool, c in pools.items():
    d = gl.get(f"{cw.GT}/pools/{pool}/trades?trade_volume_in_usd_greater_than=4")
    n = 0
    for t in (d or {}).get("data", []):
        a = t["attributes"]
        if a["kind"] != "buy" or a.get("from_token_address") != WSOL:
            continue
        sol = float(a.get("from_token_amount") or 0)
        if 0.1 <= sol <= 0.5:
            r = small[a["tx_from_address"]]
            r["buys"].append(sol)
            r["coins"].add(c["mint"])
            n += 1
    print(f"  {c['sym'][:14]:14} fdv ${c['fdv']:>12,.0f} small buys {n}")

cands = [(w, r) for w, r in small.items() if len(r["coins"]) >= 2 or len(r["buys"]) >= 3]
print(f"{len(small)} small-buy wallets, {len(cands)} on 2+ coins or 3+ buys")

out = []
for w, r in sorted(cands, key=lambda x: (-len(x[1]["coins"]), -len(x[1]["buys"]))):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getBalance", "params": [w]}).encode()
    b = cw.http(cw.RPC, body, 0.07, tries=3) or {}
    bal = ((b.get("result") or {}).get("value") or 0) / 1e9
    if bal < MIN_BAL:
        continue
    sigs = cw.rpc("getSignaturesForAddress", [w, {"limit": 1000}]) or []
    now = time.time()
    tx24 = sum(1 for s in sigs if (s.get("blockTime") or 0) >= now - 86400)
    oldest = (now - (sigs[-1].get("blockTime") or now)) / 86400 if sigs else 0
    print(f"  {w} bal {bal:8.2f} SOL coins {len(r['coins'])} small buys {len(r['buys'])} tx24h {tx24}{' (1000+ page)' if len(sigs) == 1000 and oldest < 1 else ''}")
    if tx24 > MAX_TX24 or (len(sigs) == 1000 and oldest < 1):
        continue
    out.append({"wallet": w, "why": f"small buys {len(r['buys'])} on {len(r['coins'])} coins, {bal:.1f} SOL, {tx24} tx/24h",
                "bal": round(bal, 2), "tx24": tx24, "force_copy": True})
print(f"{len(out)} wallets pass balance and activity filters")
print("=== CANDIDATES JSON")
print(json.dumps(out))
print("=== END")
