"""Dec 11: Rock asked to check the top 10 wallets of the top 20 coins for copy trading.
Read-only, free public data only.

1. Coins: CoinGecko "solana-meme-coins" category, top 20 by 24h volume, with mint addresses.
2. Wallets per coin: top 10 holders (getTokenLargestAccounts, owners that are real wallets, so
   pool vaults and program accounts are left out) and top 10 traders by SOL volume in the coin's
   busiest pool's last 300 trades (GeckoTerminal).
3. Prefilter by Rock's limits: 10+ SOL, under 100 transactions a day, 20+ transactions.
Prints the survivors as one JSON line starting SURVIVORS, and overlaps with wallets already graded.
"""
import json
import os
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw  # noqa: E402
from solders.pubkey import Pubkey  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
CG = "https://api.coingecko.com/api/v3"
KNOWN = {
    "Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q": "paper copy, MIXED 64",
    "68wNYWFaWijcbKgPdURfDPSZD4kRzNGP7kJopchm2HA4": "paper copy, NOT WORTH 20",
    "8KJTD7qM1L2btnjd2mYcnXBXP1AcrnPuw6XZJ3Zh3FxG": "paper copy, NOT WORTH 25",
    "ApEGuiswTn6o6p79AUUbN574GzQaq3biq1is6Lddqq3": "paper copy, LOOKS COPYABLE 72",
    "GkqnbJYmDKpMRxELdbRuGqMkGgPm1DbnFzLE1v5yLJ6E": "graded MIXED 63",
    "5ei9tMQft2rKHmN2juxe8zQ4XyLa3p6ZqCPqGm391Qp7": "graded UNPROVEN 45",
    "9H692HgE1fM9MGmGcrQdVGDRK1tPe1bPtiGwnwkPJV6L": "graded MIXED 57",
    "2T5NgDDidkvhJQg8AHDi74uCFwgp25pYFMRZXBaCUNBH": "graded UNPROVEN 49",
}
try:
    for s in json.load(open(os.path.join(HERE, "data", "wide_survivors.json"))):
        KNOWN.setdefault(s["wallet"], "wide search survivor (graded Dec 11)")
except Exception:  # noqa: BLE001
    pass


def body(m, p):
    return json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode()


def rpc_any(method, params):
    out = cw.http(cw.RPC, body(method, params), 0.15, tries=3)
    if out and out.get("result") is not None:
        return out["result"]
    return cw.rpc(method, params)


# 1. Coins
mk = cw.http(f"{CG}/coins/markets?vs_currency=usd&category=solana-meme-coins&order=volume_desc&per_page=20&page=1",
             gap=4) or []
coins = []
for c in mk:
    info = cw.http(f"{CG}/coins/{c['id']}?localization=false&tickers=false&market_data=false"
                   "&community_data=false&developer_data=false", gap=6) or {}
    mint = (info.get("platforms") or {}).get("solana") or ((info.get("detail_platforms") or {}).get("solana") or {}).get(
        "contract_address")
    coins.append({"id": c["id"], "sym": c["symbol"].upper(), "vol24": c.get("total_volume"),
                  "mcap": c.get("market_cap"), "mint": mint})
    print(f"coin {c['symbol'].upper():10s} vol24 ${(c.get('total_volume') or 0)/1e6:8.1f}M  mcap ${(c.get('market_cap') or 0)/1e6:9.1f}M  mint {mint}", flush=True)
coins = [c for c in coins if c["mint"]]
print(f"{len(coins)} coins with a Solana mint", flush=True)

solusd = cw.sol_usd()
wallets = defaultdict(lambda: {"src": []})
for c in coins:
    # 2a. top holders
    la = rpc_any("getTokenLargestAccounts", [c["mint"]]) or {}
    accs = [a["address"] for a in (la.get("value") or [])]
    owners = []
    if accs:
        mi = rpc_any("getMultipleAccounts", [accs, {"encoding": "jsonParsed"}]) or {}
        for a in (mi.get("value") or []):
            try:
                o = a["data"]["parsed"]["info"]["owner"]
            except Exception:  # noqa: BLE001
                continue
            if Pubkey.from_string(o).is_on_curve() and o not in owners:
                owners.append(o)
    for r, o in enumerate(owners[:10], 1):
        wallets[o]["src"].append(f"{c['sym']} holder #{r}")
    # 2b. top traders in the busiest pool's last 300 trades
    pools = (cw.http(f"{cw.GT}/tokens/{c['mint']}/pools?page=1", gap=2.3) or {}).get("data") or []
    vol = defaultdict(float)
    sides = defaultdict(set)
    if pools:
        pool = pools[0]["attributes"]["address"]
        for t in (cw.http(f"{cw.GT}/pools/{pool}/trades", gap=2.3) or {}).get("data") or []:
            a = t["attributes"]
            w = a.get("tx_from_address")
            if w:
                vol[w] += float(a.get("volume_in_usd") or 0) / solusd
                sides[w].add(a.get("kind"))
    top = sorted(vol, key=vol.get, reverse=True)[:10]
    for r, w in enumerate(top, 1):
        wallets[w]["src"].append(f"{c['sym']} trader #{r} ({vol[w]:.1f} SOL{', both ways' if len(sides[w]) == 2 else ''})")
    print(f"{c['sym']}: {len(owners[:10])} holder wallets, {len(top)} traders", flush=True)

print(f"{len(wallets)} distinct wallets", flush=True)
for w, d in wallets.items():
    if w in KNOWN:
        print(f"OVERLAP {w} {KNOWN[w]} :: {d['src']}", flush=True)

# 3. Prefilter
surv, drop = [], defaultdict(int)
for n, (w, d) in enumerate(wallets.items()):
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
    surv.append({"wallet": w, "sol": round(bal, 1), "tx_day": round(per_day, 1), "src": d["src"],
                 "known": KNOWN.get(w)})
    if n % 25 == 0:
        print(f"  {n}/{len(wallets)} prefiltered, {len(surv)} pass", flush=True)
print("dropped:", dict(drop), flush=True)
surv.sort(key=lambda s: (-len(s["src"]), s["tx_day"]))
print(f"{len(surv)} pass 10+ SOL and under 100 tx a day", flush=True)
for s in surv:
    print("  ", s, flush=True)
print("SURVIVORS " + json.dumps(surv), flush=True)
