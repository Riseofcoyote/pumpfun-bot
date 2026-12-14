"""Dec 14: grade wallets that keep buying Bqj8's coins before it does. Read-only.
Prints balance and tx a day (Rock's limits: 10+ SOL, under 100 tx a day), then the grader."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAX_TX", "300")
import copy_wallets as cw
import grade_wallets
W = os.environ["WALLETS"].split(",")
named = {}
for w in W:
    bal = ((cw.http(cw.RPC, json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getBalance", "params": [w]}).encode(), 0.1, tries=3) or {}).get("result") or {}).get("value")
    sigs = cw.rpc("getSignaturesForAddress", [w, {"limit": 1000}]) or []
    per_day = None
    if len(sigs) > 1:
        span_d = max((sigs[0]["blockTime"] - sigs[-1]["blockTime"]) / 86400, 1 / 24)
        per_day = round(len(sigs) / max(span_d, 1.0) if len(sigs) < 1000 else len(sigs) / span_d, 1)
    print(f"LIMITS {w} balance {None if bal is None else round(bal / 1e9, 2)} SOL, {per_day} tx/day, {len(sigs)} sigs", flush=True)
    named[f"{w[:8]} (buys Bqj8's coins first; {None if bal is None else round(bal / 1e9, 1)} SOL, {per_day} tx/day)"] = w
grade_wallets.run(named)
