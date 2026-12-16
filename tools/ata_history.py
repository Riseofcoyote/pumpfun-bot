"""Read-only: the transactions that touched OWNER's token account for each mint.

Usage: ata_history.py OWNER MINT [MINT ...]. Prints each transaction's time, signer,
programs invoked and the account's token change. Public mainnet RPC; moves no funds.
"""

import json
import sys
import time
import urllib.request

from solders.pubkey import Pubkey

RPC = "https://api.mainnet-beta.solana.com"
ATA = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")


def rpc(method: str, params: list) -> dict:
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    ).encode()
    req = urllib.request.Request(
        RPC, data=body, headers={"Content-Type": "application/json"}
    )
    for i in range(5):
        try:
            with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
                d = json.loads(r.read())
            if "error" not in d:
                return d
        except Exception:  # noqa: BLE001, S110
            pass
        time.sleep(2 + 2 * i)
    return {}


owner = sys.argv[1]
for mint in sys.argv[2:]:
    prog = rpc("getAccountInfo", [mint, {"encoding": "base64"}])["result"]["value"]["owner"]
    ata = Pubkey.find_program_address(
        [bytes(Pubkey.from_string(owner)), bytes(Pubkey.from_string(prog)),
         bytes(Pubkey.from_string(mint))], ATA)[0]
    print(f"== {mint} ata {ata}")
    sigs = rpc("getSignaturesForAddress", [str(ata), {"limit": 40}]).get("result") or []
    for s in reversed(sigs):
        tx = rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed",
                 "maxSupportedTransactionVersion": 1}]).get("result")
        time.sleep(0.5)
        if not tx:
            print(" ", s["signature"], "unreadable", s.get("blockTime"), s.get("err"))
            continue
        keys = tx["transaction"]["message"]["accountKeys"]
        signer = [k["pubkey"] for k in keys if k.get("signer")]
        progs = sorted({ix.get("programId") for ix in tx["transaction"]["message"]["instructions"]})
        pre = {b["accountIndex"]: int(b["uiTokenAmount"]["amount"]) for b in tx["meta"].get("preTokenBalances") or [] if b["mint"] == mint and b.get("owner") == owner}
        post = {b["accountIndex"]: int(b["uiTokenAmount"]["amount"]) for b in tx["meta"].get("postTokenBalances") or [] if b["mint"] == mint and b.get("owner") == owner}
        d = sum(post.values()) - sum(pre.values())
        oi = [k["pubkey"] for k in keys].index(owner) if owner in [k["pubkey"] for k in keys] else None
        sol = (tx["meta"]["postBalances"][oi] - tx["meta"]["preBalances"][oi]) / 1e9 if oi is not None else 0.0
        when = time.strftime("%m-%d %H:%M:%S", time.gmtime(tx.get("blockTime") or 0))
        print(f"  {when} {s['signature'][:16]} err={tx['meta']['err'] is not None} signer={','.join(x[:8] for x in signer)} tokens {d:+d} sol {sol:+.4f} progs={','.join(p[:6] for p in progs)}")
