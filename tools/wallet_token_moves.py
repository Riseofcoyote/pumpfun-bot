"""Read-only: every transaction since a time that moved a wallet's token balances.

Usage: wallet_token_moves.py WALLET SINCE_UTC [MINT ...]
SINCE_UTC like 2026-12-15T08:00. Prints, oldest first, each transaction's time,
signature, signers, top-level programs, the wallet's SOL change and its token
changes (only the given mints, if any), and where tokens the wallet lost went.
With no MINT, transactions that moved over 0.05 SOL and no token are listed too.
Public RPC only; moves no funds.
"""

import calendar
import json
import sys
import time
import urllib.request

RPC = "https://api.mainnet-beta.solana.com"
UA = {"User-Agent": "pumpfun-bot-probe/1.0", "Content-Type": "application/json"}


def rpc(method: str, params: list) -> dict | list | None:
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    ).encode()
    for i in range(6):
        try:
            req = urllib.request.Request(RPC, data=body, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:  # noqa: S310
                return json.loads(r.read()).get("result")
        except Exception as e:  # noqa: BLE001
            print(f"  rpc {method} attempt {i + 1}: {type(e).__name__} {e}", file=sys.stderr)
            time.sleep(2 + 2 * i)
    return None


def main() -> None:
    wallet = sys.argv[1]
    since = calendar.timegm(time.strptime(sys.argv[2], "%Y-%m-%dT%H:%M"))
    mints = set(sys.argv[3:])
    sigs: list[dict] = []
    before = None
    while True:
        opts: dict = {"limit": 100}
        if before:
            opts["before"] = before
        page = rpc("getSignaturesForAddress", [wallet, opts])
        if page is None:
            print("getSignaturesForAddress failed")
        if not page:
            break
        sigs += [s for s in page if (s.get("blockTime") or 0) >= since]
        if (page[-1].get("blockTime") or 0) < since:
            break
        before = page[-1]["signature"]
    sigs.reverse()
    print(f"{len(sigs)} signatures since {sys.argv[2]}")
    for s in sigs:
        if s.get("err"):
            continue
        time.sleep(0.25)
        tx = rpc(
            "getTransaction",
            [
                s["signature"],
                {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 1},
            ],
        )
        if not tx:
            print(f"?? {s['signature']} unreadable")
            continue
        meta = tx["meta"]
        keys = tx["transaction"]["message"]["accountKeys"]
        signers = [k["pubkey"] for k in keys if k.get("signer")]
        progs = sorted(
            {
                ix.get("programId", "?")
                for ix in tx["transaction"]["message"]["instructions"]
            }
        )

        def bal(rows: list, who: str | None) -> dict[tuple, int]:
            out: dict[tuple, int] = {}
            for r in rows or []:
                if who and r.get("owner") != who:
                    continue
                k = (r["mint"], r.get("owner"))
                out[k] = out.get(k, 0) + int(r["uiTokenAmount"]["amount"])
            return out

        pre, post = bal(meta["preTokenBalances"], None), bal(meta["postTokenBalances"], None)
        moves = {
            k: post.get(k, 0) - pre.get(k, 0)
            for k in set(pre) | set(post)
            if post.get(k, 0) != pre.get(k, 0)
        }
        ours = {k: v for k, v in moves.items() if k[1] == wallet}
        if mints:
            ours = {k: v for k, v in ours.items() if k[0] in mints}
        idx = [k["pubkey"] for k in keys].index(wallet)
        dsol = (meta["postBalances"][idx] - meta["preBalances"][idx]) / 1e9
        if not ours and not (not mints and abs(dsol) > 0.05):
            continue
        when = time.strftime("%m-%d %H:%M:%S", time.gmtime(tx.get("blockTime") or 0))
        print(f"\n{when} {s['signature']}")
        print(f"  signers {signers}")
        print(f"  programs {progs}")
        print(f"  wallet SOL {dsol:+.5f}")
        for (m, _), v in ours.items():
            print(f"  wallet {m} {v:+d}")
            if v < 0:
                for (m2, o2), v2 in moves.items():
                    if m2 == m and o2 != wallet and v2 > 0:
                        print(f"    -> {o2} {v2:+d}")


if __name__ == "__main__":
    main()
