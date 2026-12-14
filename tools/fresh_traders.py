"""Dec 14: find copy-trade contenders among wallets flipping today's trending pump.fun coins. Read-only.

1. GeckoTerminal trending Solana pools (24h, 5 pages), kept if the base token is a pump.fun
   mint (ends in "pump").
2. Each pool's last 300 trades: per wallet, SOL spent on buys and SOL got from sells.
3. Candidates: wallets that both bought and sold in 2+ of these coins and got back more
   SOL than they spent across them, or got back 1.5x+ on one coin with 1+ SOL in.
4. Prefilter as before: 10+ SOL, 20+ tx, under 100 tx a day, active in the last 3 days,
   and not graded before (tools/data/*.json). Prints SURVIVORS.
"""
import glob, json, os, sys, time
from collections import defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw

HERE = os.path.dirname(os.path.abspath(__file__))
KNOWN = set()
for f in glob.glob(os.path.join(HERE, "data", "*.json")):
    try:
        for s in json.load(open(f)):
            if isinstance(s, dict) and s.get("wallet"):
                KNOWN.add(s["wallet"])
    except Exception:
        pass
for f in glob.glob(os.path.join(HERE, "*.py")):
    txt = open(f).read()
    import re
    KNOWN.update(re.findall(r'"([1-9A-HJ-NP-Za-km-z]{43,44})"', txt))
print(f"{len(KNOWN)} wallets already known", flush=True)

solusd = cw.sol_usd()
pools = []
SRC = os.environ.get("POOL_SRC", "trending_pools?duration=24h")
for page in range(1, int(os.environ.get("PAGES", "5")) + 1):
    d = cw.http(f"{cw.GT}/{SRC}&page={page}", gap=2.3) or {}
    for p in d.get("data") or []:
        base = (((p.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
        mint = base.split("_", 1)[-1]
        if mint.endswith("pump"):
            pools.append((p["attributes"]["address"], p["attributes"].get("name", "")[:24], mint))
pools = list({p[2]: p for p in pools}.values())
print(f"{len(pools)} trending pump.fun pools", flush=True)

spent = defaultdict(lambda: defaultdict(float))
got = defaultdict(lambda: defaultdict(float))
for addr, name, mint in pools:
    for t in (cw.http(f"{cw.GT}/pools/{addr}/trades", gap=2.3) or {}).get("data") or []:
        a = t["attributes"]
        w = a.get("tx_from_address")
        if not w:
            continue
        sol = float(a.get("volume_in_usd") or 0) / solusd
        (spent if a.get("kind") == "buy" else got)[w][name] += sol
    print(f"  {name}", flush=True)

cands = {}
for w in set(spent) | set(got):
    both = [c for c in spent[w] if c in got[w] and spent[w][c] > 0.05]
    s_in = sum(spent[w][c] for c in both)
    s_out = sum(got[w][c] for c in both)
    big = [c for c in both if spent[w][c] >= 1 and got[w][c] >= 1.5 * spent[w][c]]
    if (len(both) >= 2 and s_out > s_in) or big:
        cands[w] = {"coins": len(both), "in": round(s_in, 2), "out": round(s_out, 2), "names": both[:5]}
print(f"{len(cands)} candidates before prefilter", flush=True)


def body(m, p):
    return json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode()


surv, drop = [], defaultdict(int)
now = time.time()
for w, c in sorted(cands.items(), key=lambda kv: -(kv[1]["out"] - kv[1]["in"]))[:150]:
    if w in KNOWN:
        drop["graded before"] += 1
        continue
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
    if now - (sigs[0].get("blockTime") or 0) > 3 * 86400:
        drop["idle 3+ days"] += 1
        continue
    span_d = max((sigs[0]["blockTime"] - sigs[-1]["blockTime"]) / 86400, 1 / 24)
    per_day = len(sigs) / max(span_d, 1.0) if len(sigs) < 1000 else len(sigs) / span_d
    if per_day >= 100:
        drop["100+ tx a day"] += 1
        continue
    surv.append({"wallet": w, "sol": round(bal, 1), "tx_day": round(per_day, 1), **c})
print("dropped:", dict(drop), flush=True)
for s in surv:
    print("  ", s, flush=True)
print("SURVIVORS " + json.dumps(surv), flush=True)
