"""Read-only check: does asking getTransaction for version 0 miss transactions?

A repo found on Dec 11 says Solana now has version 1 transactions and that a client
asking for maxSupportedTransactionVersion 0 gets error -32015 on them. Our scoring and
paper-copy scripts ask for version 0 and drop errors silently, so wallets that showed
"0 coins" may have been version 1 traders. For each wallet: fetch recent signatures,
then each transaction with version 0 and with version 1, and count what comes back.
"""
import json
import sys
import time
import urllib.request
from collections import Counter

sys.path.insert(0, "tools")
import copy_wallets as cw  # noqa: E402

WALLETS = {
    "ApEGuisw": "ApEGuiswTn6o6p79AUUbN574GzQaq3biq1is6Lddqq3",
    "GkqnbJYm": "GkqnbJYmDKpMRxELdbRuGqMkGgPm1DbnFzLE1v5yLJ6E",
    "5ei9tMQf": "5ei9tMQft2rKHmN2juxe8zQ4XyLa3p6ZqCPqGm391Qp7",
    "9H692HgE": "9H692HgE1fM9MGmGcrQdVGDRK1tPe1bPtiGwnwkPJV6L",
    "EXyRocWQ": "EXyRocWQQMWXrHFgeaH9pwAsUZQDvPz4m8qJFbmmJYiu",
    "DcPCp2qW": "DcPCp2qWNa9i8r2QVu91Xx7k1qPFdHzpErQaA2Vp8TTT",
    "862TYSvR": "862TYSvRYoiHAK3F3WwTRYAfuGiQaGdxedN9AGvRGWo2",
    "J23qr98G": "J23qr98GjGJJqKq9CBEnyRhHbmkaVxtTJNNxKu597wsA",
    "2T5NgDDi": "2T5NgDDidkvhJQg8AHDi74uCFwgp25pYFMRZXBaCUNBH",
    "Bqj8pSbj": "Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q",
}
N = 25


def raw(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    for url in (cw.RPC, cw.RPC_FALLBACK):
        for _ in range(3):
            try:
                req = urllib.request.Request(url, data=body, headers={
                    "User-Agent": "curl/8.5.0", "Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=40) as r:
                    out = json.loads(r.read())
                time.sleep(0.15 if url == cw.RPC else 0.7)
                if out.get("result") is not None or out.get("error"):
                    return out
                break
            except Exception:  # noqa: BLE001
                time.sleep(3)
    return {}


solusd = cw.sol_usd()
for name, w in WALLETS.items():
    sigs = (raw("getSignaturesForAddress", [w, {"limit": N}]).get("result") or [])
    c = Counter()
    for s in sigs:
        for ver in (0, 1):
            out = raw("getTransaction", [s["signature"], {"maxSupportedTransactionVersion": ver, "encoding": "json"}])
            if out.get("error"):
                c[f"v{ver} error {out['error'].get('code')}"] += 1
            elif out.get("result"):
                tx = out["result"]
                c[f"v{ver} ok"] += 1
                if ver == 1:
                    c[f"tx version {tx.get('version')}"] += 1
                    p = cw.parse_tx(tx, w, solusd)
                    c["v1 parsed swap" if p and p[1] else "v1 no swap parsed"] += 1
            else:
                c[f"v{ver} empty"] += 1
    print(name, len(sigs), "sigs:", dict(sorted(c.items())), flush=True)
