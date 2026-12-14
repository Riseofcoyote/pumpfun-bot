"""Paper copy of 3 wallets, Dec 10-17 2026 (Rock's yes, Dec 10). Read-only: no wallet,
no secrets, no trades. Public Solana RPC only.

For every swap one of WALLETS makes, record the price a copier would have got if it
bought or sold the same coin a few seconds later. The price at a delay is the median
execution price of the first 3 swaps through the same pool vault at or after
their slot + DELAY_SLOTS[d] (slots are ~0.4 s), found from the vault's signature list. Their own execution price is kept too.

State is one cumulative events.jsonl: the workflow passes in the previous run's file
(PREV_EVENTS) and uploads the new one, so signatures are never processed twice.
copy_paper_report.py turns the file into PnL for a 0.25 SOL copy per buy.
"""
import json
import os
import statistics
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict

RPC = os.environ.get("RPC_URL", "https://solana-rpc.publicnode.com")
RPC_FALLBACK = "https://api.mainnet-beta.solana.com"
WALLETS = [
    "Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q",
    # Dec 12 03:32Z: Rock said "Swap them": 68wNYWFa and 8KJTD7qM (grader: not worth copying) out,
    # 29Ta7qie (grader MIXED 69) and GkqnbJYm (grader MIXED 63) in. New ones start from the last 26 h.
    "29Ta7qiewTiDcfirDiBhCAhmk1DfFKTH3tEhCt5h4G61",
    # Dec 13 21:24Z: Rock said "Swap them in": GkqnbJYm and ApEGuisw (same trader, same 23 coins) out,
    # HVFZbV9T (grader MIXED 60) and 4rtj38LL (grader MIXED 65) in. New ones start from the last 26 h.
    "HVFZbV9TzwyUE4dy4vFrLDohpStFUXeiF3nkW3yJRFDE",
    "4rtj38LLrKdfMLuqUtwPf76ZxxMaschfaD7pEv8UKTbG",
    # Dec 14 19:06Z: Rock said "Add it": 3CV2e8g8 buys Bqj8's coins ~1 s before it (grader LOOKS COPYABLE 77,
    # ~220 tx/day, over his 100 limit). Starts from the last 26 h.
    "3CV2e8g8AgakoGxiFShbDoom1Eci3Vhiu6mAqiuxPoT6",
]
START = int(os.environ.get("START_TS", "1796922000"))  # 2026-12-10T17:00:00Z
STOP = int(os.environ.get("STOP_TS", "1797526800"))   # 2026-12-17T17:00:00Z
LOOKBACK_S = int(os.environ.get("LOOKBACK_S", str(26 * 3600)))
SETTLE_S = 120          # leave the newest 2 minutes for the next run
DELAY_SLOTS = {"2s": 5, "5s": 12, "15s": 37, "60s": 150}
WSOL = "So11111111111111111111111111111111111111112"
USD_MINTS = {"EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v", "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"}
PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMP_AMM = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
DEADLINE = time.time() + float(os.environ.get("RUN_MINUTES", "100")) * 60


def post(url, method, params, tries=6):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    for attempt in range(tries):
        try:
            req = urllib.request.Request(url, data=body, headers={
                "User-Agent": "curl/8.5.0", "Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read())
            if "error" in out:
                code = out["error"].get("code")
                if code in (-32007, -32009, -32004):  # slot skipped / not available
                    return {"skipped": True}
                time.sleep(2 * (attempt + 1))
                continue
            return out
        except urllib.error.HTTPError as e:
            time.sleep(3 * (attempt + 1) if e.code == 429 else 4)
        except Exception:  # noqa: BLE001
            time.sleep(3)
    return None


def rpc(method, params):
    out = post(RPC, method, params, tries=3)
    if out is None or (out.get("result") is None and not out.get("skipped")):
        time.sleep(0.6)
        out = post(RPC_FALLBACK, method, params, tries=2)
    if not out or out.get("skipped"):
        return None
    return out.get("result")


def keys_of(tx):
    """Account keys of a getTransaction (json) or getBlock ("accounts") transaction."""
    t = tx.get("transaction") or {}
    if "message" in t:
        ks = [k if isinstance(k, str) else k.get("pubkey") for k in t["message"].get("accountKeys") or []]
        la = (tx.get("meta") or {}).get("loadedAddresses") or {}
        return ks + (la.get("writable") or []) + (la.get("readonly") or [])
    return [k if isinstance(k, str) else k.get("pubkey") for k in t.get("accountKeys") or []]


def wallet_delta(tx, wallet):
    """(sol_delta, {mint: delta}, {mint: pre_balance}) for the wallet; quote in SOL."""
    meta = tx.get("meta") or {}
    if meta.get("err"):
        return None
    ks = keys_of(tx)
    if wallet not in ks:
        return None
    i = ks.index(wallet)
    sol = (meta["postBalances"][i] - meta["preBalances"][i]) / 1e9
    if i == 0:
        sol += meta.get("fee", 0) / 1e9  # judge the swap, not the network fee
    tok, pre = defaultdict(float), defaultdict(float)
    for side, sign in (("preTokenBalances", -1), ("postTokenBalances", 1)):
        for b in meta.get(side) or []:
            if b.get("owner") != wallet:
                continue
            amt = float(b["uiTokenAmount"].get("uiAmountString") or 0)
            tok[b["mint"]] += sign * amt
            if sign < 0:
                pre[b["mint"]] += amt
    sol += tok.pop(WSOL, 0.0)
    for m in list(tok):
        if m in USD_MINTS:
            tok.pop(m)
    tok = {m: d for m, d in tok.items() if abs(d) > 1e-9}
    return sol, tok, dict(pre)


def pool_vault(tx, mint, wallet):
    """The non-wallet token account for `mint` whose balance moved the most (the pool vault)."""
    meta = tx.get("meta") or {}
    ks = keys_of(tx)
    pre = {b["accountIndex"]: b for b in meta.get("preTokenBalances") or [] if b["mint"] == mint}
    best, owner, move = None, None, 0.0
    for b in meta.get("postTokenBalances") or []:
        if b["mint"] != mint or b.get("owner") == wallet:
            continue
        a = float(b["uiTokenAmount"].get("uiAmountString") or 0)
        p = float((pre.get(b["accountIndex"]) or {}).get("uiTokenAmount", {}).get("uiAmountString") or 0)
        if abs(a - p) > move:
            best, owner, move = ks[b["accountIndex"]], b.get("owner"), abs(a - p)
    return best, owner


def pool_price(tx, mint, vault, owner):
    """Execution price (SOL per token) of a swap, read from the pool side of the trade."""
    meta = tx.get("meta") or {}
    if meta.get("err"):
        return None
    ks = keys_of(tx)
    if vault not in ks:
        return None
    vi = ks.index(vault)
    dt = dsol = 0.0
    for side, sign in (("preTokenBalances", -1), ("postTokenBalances", 1)):
        for b in meta.get(side) or []:
            amt = float(b["uiTokenAmount"].get("uiAmountString") or 0)
            if b["accountIndex"] == vi:
                dt += sign * amt
            elif b["mint"] == WSOL and b.get("owner") == owner:
                dsol += sign * amt
    if dsol == 0.0 and owner in ks:  # bonding curve: SOL sits on the curve account itself
        oi = ks.index(owner)
        dsol = (meta["postBalances"][oi] - meta["preBalances"][oi]) / 1e9
    if abs(dt) < 1e-9 or abs(dsol) < 1e-9 or (dt > 0) == (dsol > 0):
        return None
    return abs(dsol) / abs(dt)


def dex_of(tx):
    ks = set(keys_of(tx))
    return "pumpfun" if PUMP in ks else "pumpswap" if PUMP_AMM in ks else "other"


def get_tx(sig):
    return rpc("getTransaction", [sig, {"maxSupportedTransactionVersion": 1, "commitment": "confirmed"}])


def vault_history(vault, slot0, max_pages=8):
    """The vault's signatures back to slot0 (newest first pages of 1000), or None if too busy."""
    out, before = [], None
    for _ in range(max_pages):
        opts = {"limit": 1000, "commitment": "confirmed"}
        if before:
            opts["before"] = before
        page = rpc("getSignaturesForAddress", [vault, opts]) or []
        out += page
        if not page or page[-1]["slot"] < slot0 or len(page) < 1000:
            return out
        before = page[-1]["signature"]
    return None


def prices_after(slot0, vault, owner, mint, skip_sig, vault_sigs):
    """Median execution price of the first 3 pool swaps at or after slot0."""
    if not vault_sigs:
        return None, None
    got = []
    later = sorted((x for x in vault_sigs if x["slot"] >= slot0 and not x.get("err")
                    and x["signature"] != skip_sig), key=lambda x: x["slot"])
    for x in later[:8]:
        tx = get_tx(x["signature"])
        p = pool_price(tx, mint, vault, owner) if tx else None
        if p:
            got.append((x["slot"], p))
        if len(got) >= 3:
            break
    if not got:
        return None, None
    return statistics.median(p for _, p in got), got[-1][0] - slot0


def load(path):
    out = []
    if path and os.path.exists(path):
        with open(path) as f:
            out = [json.loads(line) for line in f if line.strip()]
    return out


def main():
    prev = load(os.environ.get("PREV_EVENTS", "prev/events.jsonl"))
    done = {e["sig"] for e in prev}
    print(f"previous events: {len(prev)}")
    now = int(time.time())
    lo, hi = max(START, now - LOOKBACK_S), min(STOP, now - SETTLE_S)
    if lo >= hi:
        print("outside the paper window; nothing to do")
    new = []
    for w in WALLETS:
        if lo >= hi:
            break
        sigs, before = [], None
        while True:
            opts = {"limit": 1000, "commitment": "confirmed"}
            if before:
                opts["before"] = before
            page = rpc("getSignaturesForAddress", [w, opts]) or []
            sigs += page
            if len(page) < 1000 or (page and (page[-1].get("blockTime") or 0) < lo):
                break
            before = page[-1]["signature"]
        todo = [x for x in sigs if not x.get("err") and lo <= (x.get("blockTime") or 0) <= hi
                and x["signature"] not in done]
        todo.sort(key=lambda x: x["slot"])
        print(f"{w[:8]}: {len(sigs)} signatures, {len(todo)} new in window")
        for x in todo:
            if time.time() > DEADLINE:
                print("deadline reached; the next run continues")
                break
            tx = get_tx(x["signature"])
            d = wallet_delta(tx, w) if tx else None
            if not d:
                continue
            sol, tok, pre = d
            if len(tok) != 1 or abs(sol) < 0.01:
                done.add(x["signature"])
                continue
            mint, dtok = next(iter(tok.items()))
            side = "buy" if dtok > 0 and sol < 0 else "sell" if dtok < 0 and sol > 0 else None
            if not side:
                continue
            vault, owner = pool_vault(tx, mint, w)
            t0 = time.time()
            ev = {"sig": x["signature"], "wallet": w, "mint": mint, "side": side, "slot": x["slot"],
                  "ts": x.get("blockTime"), "sol": round(sol, 9), "tokens": dtok,
                  "pre_tokens": pre.get(mint, 0.0), "their_price": abs(sol) / abs(dtok),
                  "dex": dex_of(tx), "vault": vault, "fills": {}}
            if vault and os.environ.get("SLOT_FILLS") == "1":  # slow; off by default, the report uses 1-minute candles instead
                t0 = time.time()
                vs = vault_history(vault, x["slot"])
                for name, k in DELAY_SLOTS.items():
                    p, lag = prices_after(x["slot"] + k, vault, owner, mint, x["signature"], vs)
                    ev["fills"][name] = {"price": p, "extra_slots": lag}
            new.append(ev)
            done.add(x["signature"])
            f = {k: (round(v["price"] / ev["their_price"] - 1, 4) if v["price"] else None)
                 for k, v in ev["fills"].items()}
            print(f"  {side:4} {mint[:6]} {abs(sol):.3f} SOL {ev['dex']:8} vs their price {f} ({time.time() - t0:.0f}s)")
    os.makedirs("out", exist_ok=True)
    allev = sorted(prev + new, key=lambda e: e["slot"])
    with open("out/events.jsonl", "w") as f:
        for e in allev:
            f.write(json.dumps(e) + "\n")
    print(f"new events: {len(new)}, total {len(allev)}")


if __name__ == "__main__":
    sys.exit(main())
