"""Print the on-chain status of transaction signatures (public RPC, read-only).

Usage: sig_status.py <sig> [<sig> ...]
"""

import json
import sys
import urllib.request

RPC = "https://api.mainnet-beta.solana.com"


def rpc(method: str, params: list) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    req = urllib.request.Request(
        RPC, body.encode(), {"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.load(r)


sigs = sys.argv[1:]
res = rpc("getSignatureStatuses", [sigs, {"searchTransactionHistory": True}])
for sig, st in zip(sigs, res.get("result", {}).get("value", [])):
    print(sig[:16], "NOT FOUND" if st is None else json.dumps(st))
