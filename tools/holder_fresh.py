"""Dec 15: the 10+ SOL holders of yvFu with very short histories. Read-only.
For each: first and last activity, who funded it, its SOL and token moves, so we can see
whether they're new wallets funded from one place (a bundle) or real traders."""
import json, os, sys, time
from collections import defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw
YVFU = "yvFuZg14s8RND9rKXjfvhfSkHNd9fSfqZsTewXYpump"
W = ["H12YcVACq4htzEEfKyDxzP9JftbPLcyVdpNWEcKoMNJb", "HFbNSqTk49Ptj4g6QCNvb37B8JQigD3545MYqS13e5Qp",
     "7B4CpzNyaZGsvCsGiMNWPQxWFUUxcvwYJSpsXJ74PNvo", "oKEiRfiviYgnz4eKGnRAC9YW5HEcf67tX4DkDs2765P",
     "2ywveKWfeWQy27e5est9fwNK65g913j4SBxp4kcPzcNg", "8uK5XaqEXEACcHATc8m4CdACjR2C1Mhbnko2PC1yMxtn",
     "Hg5pyswtADB5hpxzaFFZsvT3rYE56dz97sW69ze1Cutc", "8KUyJuaw1BzVGaYtQHiaC1g5r9fJWzFVAZRnWr4Fw4S3",
     "6qq5Dr8wLbGJGfbT2saMR2rBY6pqxSkdP9c1vuJTuKw2", "9wWQ5YucoGskksXgr11LdiM44hcHTWsokmBgRTyNYbxL"]
def funders_has(f, w):
    return any(w in v for v in f.values())


iso = lambda t: time.strftime("%m-%d %H:%M", time.gmtime(t)) if t else "?"
# when was the coin made
ms = cw.rpc("getSignaturesForAddress", [YVFU, {"limit": 1000}]) or []
print(f"yvFu newest 1000 sigs span {iso(ms[-1]['blockTime']) if ms else '?'} to {iso(ms[0]['blockTime']) if ms else '?'}")
funders = defaultdict(list)
for w in W:
    s = cw.rpc("getSignaturesForAddress", [w, {"limit": 1000}]) or []
    rows = []
    for x in reversed(s):
        tx = cw.rpc("getTransaction", [x["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])
        if not tx:
            continue
        meta = tx.get("meta") or {}
        ks = [k if isinstance(k, str) else k.get("pubkey") for k in tx["transaction"]["message"]["accountKeys"]]
        if w not in ks:
            continue
        i = ks.index(w)
        d = [(meta["postBalances"][j] - meta["preBalances"][j]) / 1e9 for j in range(len(ks))]
        tok = defaultdict(float)
        for side, sign in (("preTokenBalances", -1), ("postTokenBalances", 1)):
            for b in meta.get(side) or []:
                if b.get("owner") == w and b.get("mint") != cw.WSOL:
                    tok[b["mint"]] += sign * float(b["uiTokenAmount"].get("uiAmountString") or 0)
        tok = {m[:6]: round(v) for m, v in tok.items() if abs(v) > 1e-9}
        cp = None
        if not tok and abs(d[i]) > 0.001:
            j = (min if d[i] > 0 else max)((j for j in range(len(ks)) if j != i), key=lambda j: d[j])
            cp = ks[j]
            if d[i] > 0 and not funders_has(funders, w):
                funders[cp].append(w)
        rows.append({"t": iso(x.get("blockTime")), "sol": round(d[i], 3), "tok": tok, "cp": cp,
                     "err": bool(x.get("err")), "payer": ks[0][:8] if ks[0] != w else "self"})
    print(f"\n#### {w}  {len(s)} tx")
    for r in rows[:25]:
        print("   ", json.dumps(r))
    if len(rows) > 25:
        print(f"    ... {len(rows) - 25} more; last {json.dumps(rows[-1])}")
print("\nFUNDERS (first SOL in from):")
for f, ws in funders.items():
    print(f"  {f}  -> {len(ws)} wallets: {[w[:8] for w in ws]}")
