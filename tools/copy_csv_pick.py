"""Dec 10: wallets that made money on coin 7QnHs... (Rock's Solscan export, Apr-Oct 2026).
Keep those holding 10+ SOL with 150 or fewer transactions in 24 h, then score up to 3
on 30 days with the paper copy test (copy_month.py). Read-only."""
import json, os, sys, time
os.environ.setdefault("MAX_TX", "1500")
os.environ.setdefault("SLOW_BUDGET", "1000")
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
import copy_wallets as cw  # noqa: E402
import copy_month  # noqa: E402

raw = json.load(open(os.path.join(here, "data", "csv_rock_raw.json")))
out = []
for c in raw:
    w = c["wallet"]
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getBalance", "params": [w]}).encode()
    b = cw.http(cw.RPC, body, 0.07, tries=3) or {}
    bal = ((b.get("result") or {}).get("value") or 0) / 1e9
    sigs = cw.rpc("getSignaturesForAddress", [w, {"limit": 1000}]) or []
    now = time.time()
    tx24 = sum(1 for s in sigs if (s.get("blockTime") or 0) >= now - 86400)
    tx30 = sum(1 for s in sigs if (s.get("blockTime") or 0) >= now - 30 * 86400)
    print(f"  {w} bal {bal:8.2f} SOL tx24h {tx24} tx30d(of last 1000) {tx30} | {c['why']}")
    if bal < 10 or tx24 > 150 or tx30 == 0 or (len(sigs) == 1000 and tx24 >= 1000):
        continue
    out.append({"wallet": w, "why": f"{c['why']}, {bal:.1f} SOL, {tx24} tx/24h", "bal": round(bal, 2),
                "tx24": tx24, "force_copy": True})
print(f"{len(out)} of {len(raw)} pass balance and activity")
print("=== CANDIDATES JSON")
print(json.dumps(out))
print("=== END")
json.dump(out[:3], open(os.path.join(here, "data", "csv_rock.json"), "w"))
if out:
    copy_month.run("csv_rock")
