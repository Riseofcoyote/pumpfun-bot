"""Look into one wallet: FPn6ocxb, creator of T37, which sent Bqj8 0.028 SOL.

Read-only: public RPC only. No wallet is loaded and nothing is signed.
Prints: balance, history size, what its transactions are (coin creates, creator
fee claims, swaps, plain SOL transfers), every transaction that touches a
cluster wallet in full, how many different wallets it sends small amounts to,
and its first funder if the history is short enough to reach.
"""
import json
import os
import sys
import time
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw  # noqa: E402

T0 = time.time()
DEADLINE = 100 * 60
W = os.environ.get("WALLET", "FPn6ocxbVutGXmWirj8JNinfBHagr8drjd7zN3wFAkqR")
PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMPSWAP = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
MEMO = {"MemoSq4gqABAXKb96qnH8TzNmo1gNWzx6sbeu9Q1x6Q", "Memo1UhkJRfHyvLMcVucJwxXeuD728EqVDDwQDxFMNo"}
CLUSTER = {
    "Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q": "Bqj8",
    "3CV2e8g8AgakoGxiFShbDoom1Eci3Vhiu6mAqiuxPoT6": "3CV2",
    "9shBHjviUuynNdSS7Rks6jzqBYqB4aoGkAVU1gJpBkqt": "9shB",
    "DS3zXctx6KJdajUSLmdTsaG5wdF87wokWxqTowMkFvyW": "DS3z",
    "9fcMp3GNGnd3qTn4krE399UYEsUNfkVsXQvo8np47NGW": "9fcM",
    "3AoQmpHaVTV3tcZqWAFrYgtCPqkMkdgxib9MjtvDRsom": "3Aoq",
    "DZcyYa9aPRFnbkDPn3HYvfpiRH9GBz3EjTB5fLjk8Vge": "DZcy",
}
T37 = "DSKsi4GQpKhmNkVp5L3axoxxPX2b3mZs1Lr8xdVLQewj"
MAX_PAGES = int(os.environ.get("MAX_PAGES", "25"))
MAX_TX = int(os.environ.get("MAX_TX", "2500"))


def keys_of(tx):
    return [k if isinstance(k, str) else k.get("pubkey") for k in tx["transaction"]["message"]["accountKeys"]]


def get_tx(sig):
    return cw.rpc("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])


def iso(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(ts)) if ts else "?"


def main():
    bal = (cw.rpc("getBalance", [W]) or {}).get("value", 0) / 1e9
    print(f"WALLET {W}  balance {bal:.3f} SOL")
    allsigs, before, reached = [], None, False
    for _ in range(MAX_PAGES):
        p = {"limit": 1000}
        if before:
            p["before"] = before
        s = cw.rpc("getSignaturesForAddress", [W, p]) or []
        allsigs += s
        if len(s) < 1000:
            reached = True
            break
        before = s[-1]["signature"]
    ok = [s for s in allsigs if not s.get("err")]
    print(f"history: {len(allsigs)} signatures ({len(ok)} ok), reached start: {reached}, "
          f"from {iso(allsigs[-1].get('blockTime') if allsigs else None)} to {iso(allsigs[0].get('blockTime') if allsigs else None)}")
    per_day = Counter(iso(s.get("blockTime"))[:10] for s in allsigs)
    print("tx per day:", dict(sorted(per_day.items())[-14:]))

    kinds = Counter()
    creates, fee_claims = [], 0.0
    out_to = defaultdict(lambda: [0, 0.0])
    in_from = defaultdict(lambda: [0, 0.0])
    trades = defaultdict(lambda: [0, 0.0])  # mint -> [n, sol net]
    cluster_txs = []
    funder_cands = []
    # newest first; when the start is reached, also read the oldest few for the funder
    pick = ok[:MAX_TX]
    if reached and len(ok) > MAX_TX:
        pick += ok[-10:]
    for n, s in enumerate(pick):
        if time.time() - T0 > DEADLINE:
            print("deadline at tx", n)
            break
        tx = get_tx(s["signature"])
        if not tx:
            kinds["unreadable"] += 1
            continue
        meta = tx.get("meta") or {}
        ks = keys_of(tx)
        if W not in ks:
            continue
        i = ks.index(W)
        logs = meta.get("logMessages") or []
        d = [(meta["postBalances"][j] - meta["preBalances"][j]) / 1e9 for j in range(len(ks))]
        tok = defaultdict(float)
        for side, sign in (("preTokenBalances", -1), ("postTokenBalances", 1)):
            for b in meta.get(side) or []:
                if b.get("owner") == W and b.get("mint") != cw.WSOL:
                    tok[b["mint"]] += sign * float(b["uiTokenAmount"].get("uiAmountString") or 0)
        tok = {m: v for m, v in tok.items() if abs(v) > 1e-9}
        text = " ".join(logs)
        hit = [CLUSTER[k] for k in ks if k in CLUSTER]
        if hit:
            memos = [l for l in logs if "Memo" in l and "len" in l]
            others = [(ks[j], round(d[j], 4)) for j in range(len(ks)) if j != i and abs(d[j]) > 0]
            cluster_txs.append({"sig": s["signature"], "time": iso(s.get("blockTime")), "cluster": hit,
                                "w_sol": round(d[i], 4), "tokens": tok, "balance_changes": others[:12],
                                "n_accounts": len(ks), "memo_logs": memos[:3], "fee_payer": ks[0]})
        if PUMP in ks and ("Instruction: Create" in text) and ks[0] == W:
            kinds["create"] += 1
            creates.append((iso(s.get("blockTime")), [m for m in tok] or "?"))
            continue
        if "CollectCreatorFee" in text or "CollectCoinCreatorFee" in text or "collect_coin_creator_fee" in text:
            kinds["creator_fee_claim"] += 1
            fee_claims += max(d[i], 0)
            continue
        if tok:
            kinds["swap/token"] += 1
            for m in tok:
                trades[m][0] += 1
                trades[m][1] += d[i]
            continue
        if abs(d[i]) >= 0.000001 and abs(d[i]) > 0.00001:
            if d[i] > 0:
                j = min((j for j in range(len(ks)) if j != i), key=lambda j: d[j])
                in_from[ks[j]][0] += 1
                in_from[ks[j]][1] += d[i]
                kinds["sol_in"] += 1
                if reached and s in ok[-10:]:
                    funder_cands.append((s.get("blockTime") or 0, ks[j], round(d[i], 3)))
            else:
                # sends: count every wallet that gained SOL (multi-send airdrops)
                recips = [(ks[j], d[j]) for j in range(len(ks)) if j != i and d[j] > 0]
                kinds["sol_out" if len(recips) <= 1 else "sol_out_multi"] += 1
                for r, amt in recips:
                    out_to[r][0] += 1
                    out_to[r][1] += amt
            continue
        kinds["other"] += 1
    print("\nKINDS", dict(kinds))
    print(f"coins created (pump.fun, as fee payer): {len(creates)}")
    for c in creates[:30]:
        print("   ", c)
    print(f"creator fees claimed: {fee_claims:.3f} SOL")
    print(f"\nSOL IN from {len(in_from)} wallets; top:")
    for a, (n, v) in sorted(in_from.items(), key=lambda kv: -kv[1][1])[:12]:
        print(f"   {a} {CLUSTER.get(a, '')}  {n}x  +{v:.3f}")
    small = [a for a, (n, v) in out_to.items() if v / max(n, 1) < 0.05]
    print(f"\nSOL OUT to {len(out_to)} wallets ({len(small)} got under 0.05 SOL a send); top by amount:")
    for a, (n, v) in sorted(out_to.items(), key=lambda kv: -kv[1][1])[:12]:
        print(f"   {a} {CLUSTER.get(a, '')}  {n}x  {v:.4f}")
    print(f"\nTRADED {len(trades)} tokens; T37 rows: {trades.get(T37)}; top by SOL:")
    for m, (n, v) in sorted(trades.items(), key=lambda kv: -abs(kv[1][1]))[:12]:
        print(f"   {m}  {n}x  {v:+.3f}")
    fc = min(funder_cands) if funder_cands else None
    print(f"\nFIRST FUNDER: {(fc[1], fc[2], iso(fc[0])) if fc else None}")
    print(f"\nTX TOUCHING BQJ8'S GROUP: {len(cluster_txs)}")
    for c in cluster_txs:
        print("CLUSTERTX " + json.dumps(c))
    print(f"\ndone in {(time.time() - T0) / 60:.1f} min")


if __name__ == "__main__":
    main()
