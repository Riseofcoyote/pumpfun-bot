"""Read-only: what transactions did to a wallet (SOL and token balance changes, log tail).

Usage: tx_probe.py WALLET SIG [SIG ...]. Public mainnet RPC; moves no funds.
"""
import json
import sys
import urllib.request

RPC = "https://api.mainnet-beta.solana.com"


def rpc(method: str, params: list) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(RPC, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310
        return json.loads(r.read())


wallet, sigs = sys.argv[1], sys.argv[2:]
for sig in sigs:
    tx = rpc("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])["result"]
    if not tx:
        print(sig[:12], "not found")
        continue
    meta, msg = tx["meta"], tx["transaction"]["message"]
    keys = [k["pubkey"] if isinstance(k, dict) else k for k in msg["accountKeys"]]
    i = keys.index(wallet)
    print(f"\n== {sig[:12]} slot {tx['slot']} err {meta['err']} fee {meta['fee']}")
    print(f"SOL change {(meta['postBalances'][i] - meta['preBalances'][i]) / 1e9:+.6f}")
    pre = {(b["mint"], b.get("owner")): b["uiTokenAmount"]["uiAmountString"] for b in meta.get("preTokenBalances") or []}
    post = {(b["mint"], b.get("owner")): b["uiTokenAmount"]["uiAmountString"] for b in meta.get("postTokenBalances") or []}
    for k in sorted(set(pre) | set(post)):
        if k[1] == wallet:
            print("token", k[0], pre.get(k), "->", post.get(k))
    for ins in msg["instructions"]:
        print("ix", ins.get("programId"))
    for line in (meta.get("logMessages") or [])[-25:]:
        print("  ", line[:200])
