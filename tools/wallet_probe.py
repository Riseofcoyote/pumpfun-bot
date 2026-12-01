"""Read-only: a wallet's SOL, its non-zero token balances, and signature statuses.

Usage: wallet_probe.py WALLET [SIG ...]. Public mainnet RPC; moves no funds.
"""
import json
import sys
import urllib.request

RPC = "https://api.mainnet-beta.solana.com"
TOKEN_PROGRAMS = ("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA", "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb")


def rpc(method: str, params: list) -> dict:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(RPC, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
        return json.loads(r.read())


wallet, sigs = sys.argv[1], sys.argv[2:]
print("SOL", rpc("getBalance", [wallet])["result"]["value"] / 1e9)
for prog in TOKEN_PROGRAMS:
    res = rpc("getTokenAccountsByOwner", [wallet, {"programId": prog}, {"encoding": "jsonParsed"}])
    for acc in res["result"]["value"]:
        info = acc["account"]["data"]["parsed"]["info"]
        amt = info["tokenAmount"]
        if int(amt["amount"]) > 0:
            print("token", info["mint"], amt["uiAmountString"])
if sigs:
    st = rpc("getSignatureStatuses", [sigs, {"searchTransactionHistory": True}])["result"]["value"]
    for s, v in zip(sigs, st):
        print("sig", s[:12], json.dumps(v))
