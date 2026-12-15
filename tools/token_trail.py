"""Read-only: every transaction that touched a wallet's token account for each mint.

Usage: token_trail.py WALLET MINT [MINT ...]. For each mint, derives the wallet's
associated token account under both token programs and prints, per transaction,
time, status, the wallet's SOL change, its token change, the programs invoked and
the signers. Public mainnet RPC; moves no funds.
"""

import json
import sys
import time
import urllib.request

from solders.pubkey import Pubkey

RPC = "https://api.mainnet-beta.solana.com"
ATA = Pubkey.from_string("ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL")
PROGRAMS = {
    "spl": Pubkey.from_string("TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"),
    "t22": Pubkey.from_string("TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"),
}


def rpc(method: str, params: list) -> dict | list | None:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    for i in range(5):
        try:
            req = urllib.request.Request(RPC, data=body, headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310
                return json.loads(r.read()).get("result")
        except Exception:  # noqa: BLE001
            time.sleep(2 + 3 * i)
    return None


wallet, mints = sys.argv[1], sys.argv[2:]
owner = Pubkey.from_string(wallet)
for mint in mints:
    m = Pubkey.from_string(mint)
    for name, prog in PROGRAMS.items():
        ata = Pubkey.find_program_address([bytes(owner), bytes(prog), bytes(m)], ATA)[0]
        sigs = rpc("getSignaturesForAddress", [str(ata), {"limit": 50}]) or []
        if not sigs:
            continue
        print(f"\n== {mint} ata {ata} ({name}) {len(sigs)} txs")
        for s in reversed(sigs):
            time.sleep(0.4)
            tx = rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed",
                                                         "maxSupportedTransactionVersion": 1}])
            when = time.strftime("%m-%d %H:%M:%S", time.gmtime(s.get("blockTime") or 0))
            if not tx:
                print(f"  {when} {s['signature'][:16]} unreadable err={s.get('err')}")
                continue
            meta, msg = tx["meta"], tx["transaction"]["message"]
            keys = [k["pubkey"] for k in msg["accountKeys"]]
            signers = [k["pubkey"][:8] for k in msg["accountKeys"] if k.get("signer")]
            sol = 0.0
            if wallet in keys:
                i = keys.index(wallet)
                sol = (meta["postBalances"][i] - meta["preBalances"][i]) / 1e9
            tok = 0.0
            for side, sign in (("preTokenBalances", -1), ("postTokenBalances", 1)):
                for b in meta.get(side) or []:
                    if b.get("owner") == wallet and b.get("mint") == mint:
                        tok += sign * float(b["uiTokenAmount"]["uiAmount"] or 0)
            progs = sorted({ix.get("programId", "")[:6] for ix in msg["instructions"]})
            print(f"  {when} {s['signature'][:20]} err={meta.get('err')} sol {sol:+.4f} "
                  f"tok {tok:+.2f} signers {signers} progs {progs}")
