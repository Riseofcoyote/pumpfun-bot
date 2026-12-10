"""Dec 10: why do some active wallets parse to 0 coins? Print raw deltas for recent tx. Read-only."""
import os, sys, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw
W = ["5ei9tMQft2rKHmN2juxe8zQ4XyLa3p6ZqCPqGm391Qp7", "ApEGuiswTn6o6p79AUUbN574GzQaq3biq1is6Lddqq3",
     "J23qr98GjGJJqKq9CBEnyRhHbmkaVxtTJNNxKu597wsA"]
print("sol_usd", cw.sol_usd())
for w in W:
    sigs = cw.rpc("getSignaturesForAddress", [w, {"limit": 12}]) or []
    print("=== ", w)
    for s in sigs:
        tx = cw.rpc("getTransaction", [s["signature"], {"maxSupportedTransactionVersion": 0, "encoding": "json"}])
        if not tx:
            print("  no tx"); continue
        meta = tx["meta"]; msg = tx["transaction"]["message"]
        keys = [k if isinstance(k, str) else k.get("pubkey") for k in msg["accountKeys"]]
        la = meta.get("loadedAddresses") or {}
        allk = keys + la.get("writable", []) + la.get("readonly", [])
        i = allk.index(w) if w in allk else -1
        sold = (meta["postBalances"][i] - meta["preBalances"][i]) / 1e9 if i >= 0 else None
        toks = {}
        owners = set()
        for side, sg in (("preTokenBalances", -1), ("postTokenBalances", 1)):
            for b in meta.get(side) or []:
                owners.add(b.get("owner"))
                if b.get("owner") == w:
                    toks[b["mint"][:6]] = toks.get(b["mint"][:6], 0) + sg * float(b["uiTokenAmount"].get("uiAmountString") or 0)
        progs = sorted({allk[ix["programIdIndex"]][:6] for ix in msg["instructions"]})
        print(f"  idx {i} nkeys {len(keys)} feepayer {keys[0][:6]} sol {sold} tok {toks} parse {cw.parse_tx(tx, w, 150.0)} progs {progs} err {meta.get('err')}")
