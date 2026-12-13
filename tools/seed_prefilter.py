"""Dec 13: prefilter the 598 KOL / smart-money wallets bundled in src/kolwatch/seed_kols.json
by Rock's limits before grading: 10+ SOL, under 100 transactions a day, 20+ transactions,
and active in the last 3 days. Skips wallets already graded. Read-only, public RPC only.
Run as a shard: SHARD (0-based) of NSHARDS. Prints one JSON line starting SURVIVORS."""
import glob
import json
import os
import sys
import time
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import copy_wallets as cw  # noqa: E402

SHARD, NSH = int(os.environ.get("SHARD", "0")), int(os.environ.get("NSHARDS", "1"))
rows = json.load(open(os.path.join(HERE, "..", "src", "kolwatch", "seed_kols.json")))
old = "".join(open(f).read() for f in glob.glob(os.path.join(HERE, "data", "*.json")))
rows = [r for r in rows if r.get("wallet") and r["wallet"] not in old]
rows = rows[SHARD::NSH]
print(f"shard {SHARD}/{NSH}: {len(rows)} wallets to check", flush=True)
body = lambda m, p: json.dumps({"jsonrpc": "2.0", "id": 1, "method": m, "params": p}).encode()  # noqa: E731
now = time.time()
surv, drop = [], defaultdict(int)
for n, r in enumerate(rows):
    w = r["wallet"]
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
    surv.append({"wallet": w, "sol": round(bal, 1), "tx_day": round(per_day, 1), "name": r.get("name"),
                 "kind": r.get("kind"), "src": r.get("src"), "profit_30d_sol": r.get("profit_30d_sol")})
    if n % 25 == 0:
        print(f"  {n}/{len(rows)} checked, {len(surv)} pass", flush=True)
print("dropped:", dict(drop), flush=True)
print(f"{len(surv)} pass", flush=True)
for s in surv:
    print("  ", s, flush=True)
print("SURVIVORS " + json.dumps(surv), flush=True)
