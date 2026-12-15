"""Dec 15: screen the 1000 holders of yvFu (Rock's export) against his copy limits. Read-only.
Keeps plain wallets (system-owned, so no pools, curves or program accounts) with 10+ SOL,
then reads their latest 1000 signatures for trades a day and last activity."""
import csv, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw

SYS = "11111111111111111111111111111111"
rows = list(csv.DictReader(open(os.path.join(os.path.dirname(__file__), "data", "yvfu_holders_dec15.csv"))))
owners = [r["Account"] for r in rows]
pct = {r["Account"]: r["Percentage"] for r in rows}
info = {}
for i in range(0, len(owners), 100):
    chunk = owners[i:i + 100]
    r = cw.rpc("getMultipleAccounts", [chunk, {"encoding": "base64", "dataSlice": {"offset": 0, "length": 0}}]) or {}
    for a, acc in zip(chunk, r.get("value") or []):
        info[a] = acc
kinds = {"wallet": 0, "program-owned": 0, "missing": 0}
rich = []
for a in owners:
    acc = info.get(a)
    if not acc:
        kinds["missing"] += 1
        continue
    if acc.get("owner") != SYS or acc.get("executable"):
        kinds["program-owned"] += 1
        print(f"SKIP {a} owner {acc.get('owner')} holds {pct[a]}%")
        continue
    kinds["wallet"] += 1
    bal = acc["lamports"] / 1e9
    if bal >= 10:
        rich.append((a, bal))
print("KINDS", kinds, "with 10+ SOL:", len(rich), flush=True)
now = time.time()
for a, bal in rich:
    s = cw.rpc("getSignaturesForAddress", [a, {"limit": 1000}]) or []
    if not s:
        print("SCREEN " + json.dumps({"w": a, "sol": round(bal, 1), "tx_day": 0, "last_h": None, "pct": pct[a]}), flush=True)
        continue
    span = max((s[0]["blockTime"] - s[-1]["blockTime"]) / 86400, 1.0)
    per_day = len(s) / span
    print("SCREEN " + json.dumps({"w": a, "sol": round(bal, 1), "tx_day": round(per_day, 1), "n": len(s),
                                  "fail": sum(1 for x in s if x.get("err")),
                                  "last_h": round((now - s[0]["blockTime"]) / 3600, 1), "pct": pct[a]}), flush=True)
