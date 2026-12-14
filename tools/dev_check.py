"""Are Bqj8 and the wallets that buy just before it the devs of its coins?

Read-only: public RPC only. No wallet is loaded and nothing is signed.

1. Creator of each coin Bqj8 bought (tools/data/bqj8_coin_links_dec14.json plus
   the paper-copy events in prev/events.jsonl for the cluster wallets):
   - pump.fun coins: the `creator` field of the bonding-curve account
     (seeds ["bonding-curve", mint], bytes 49..81).
   - every coin: fee payer of the oldest transaction on the Metaplex metadata
     account (that is the create transaction), and whether any cluster wallet
     is in that create transaction (a bundled dev buy).
2. First funder of each cluster wallet and of every creator seen 2+ times: the
   account that sent SOL in the wallet's first transaction, one more level up
   for the cluster wallets' funders.
3. Plain SOL transfers in each cluster wallet's latest transactions: who it
   sends to or receives from, and whether two cluster wallets share one.
"""
import json
import os
import sys
import time
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw  # noqa: E402
from solders.pubkey import Pubkey  # noqa: E402
import base64  # noqa: E402

T0 = time.time()
DEADLINE = 105 * 60
PUMP = Pubkey.from_string("6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P")
META = Pubkey.from_string("metaqbxxUerdq28cj1RbAWkYQm3ybzjb6a8bt518x1s")
WSOL = cw.WSOL
CLUSTER = {
    "Bqj8": "Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q",
    "3CV2": "3CV2e8g8AgakoGxiFShbDoom1Eci3Vhiu6mAqiuxPoT6",
    "9shB": "9shBHjviUuynNdSS7Rks6jzqBYqB4aoGkAVU1gJpBkqt",
    "DS3z": "DS3zXctx6KJdajUSLmdTsaG5wdF87wokWxqTowMkFvyW",
    "9fcM": "9fcMp3GNGnd3qTn4krE399UYEsUNfkVsXQvo8np47NGW",
    "3Aoq": "3AoQmpHaVTV3tcZqWAFrYgtCPqkMkdgxib9MjtvDRsom",
    "DZcy": "DZcyYa9aPRFnbkDPn3HYvfpiRH9GBz3EjTB5fLjk8Vge",
}
NAME = {v: k for k, v in CLUSTER.items()}
FUND_PAGES = int(os.environ.get("FUND_PAGES", "40"))
TRANSFER_TX = int(os.environ.get("TRANSFER_TX", "500"))


def short(a):
    return NAME.get(a, a[:8] if a else "?")


def late():
    return time.time() - T0 > DEADLINE


def keys_of(tx):
    ks = tx["transaction"]["message"]["accountKeys"]
    return [k if isinstance(k, str) else k.get("pubkey") for k in ks]


def get_tx(sig):
    return cw.rpc("getTransaction", [sig, {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])


def sigs(addr, before=None, limit=1000):
    p = {"limit": limit}
    if before:
        p["before"] = before
    return cw.rpc("getSignaturesForAddress", [addr, p]) or []


def oldest_sigs(addr, max_pages):
    """Walk back to the address's first signatures. Returns (oldest page, reached_start, pages)."""
    before, page = None, []
    for n in range(1, max_pages + 1):
        s = sigs(addr, before)
        if not s:
            return page, bool(page), n
        page = s
        if len(s) < 1000:
            return page, True, n
        before = s[-1]["signature"]
        if late():
            break
    return page, False, max_pages


# ---------- 1. creators ----------
def load_mints():
    mints = {}
    for c in json.load(open(os.path.join(os.path.dirname(__file__), "data", "bqj8_coin_links_dec14.json"))):
        mints[c["mint"]] = {"sym": c.get("sym"), "dex": c.get("dex"), "buyers": {"Bqj8"}}
    try:
        for line in open("prev/events.jsonl"):
            e = json.loads(line)
            if e.get("wallet") in NAME and e.get("side") == "buy":
                m = mints.setdefault(e["mint"], {"sym": None, "dex": e.get("dex"), "buyers": set()})
                m["buyers"].add(NAME[e["wallet"]])
    except FileNotFoundError:
        print("no prev/events.jsonl")
    return mints


def curve_creators(mints):
    pdas = {}
    for m in mints:
        try:
            pdas[m] = str(Pubkey.find_program_address([b"bonding-curve", bytes(Pubkey.from_string(m))], PUMP)[0])
        except Exception:  # noqa: BLE001
            pass
    out = {}
    items = list(pdas.items())
    for i in range(0, len(items), 100):
        chunk = items[i:i + 100]
        r = cw.rpc("getMultipleAccounts", [[p for _, p in chunk], {"encoding": "base64"}]) or {}
        for (m, _), acc in zip(chunk, r.get("value") or []):
            if not acc or acc.get("owner") != str(PUMP):
                continue
            data = base64.b64decode(acc["data"][0])
            if len(data) >= 81:
                out[m] = str(Pubkey.from_bytes(data[49:81]))
    return out


def create_tx_info(mint):
    """Fee payer of the coin's create transaction, via the metadata account's oldest signature."""
    try:
        meta = str(Pubkey.find_program_address([b"metadata", bytes(META), bytes(Pubkey.from_string(mint))], META)[0])
    except Exception:  # noqa: BLE001
        return None
    s = sigs(meta, limit=1000)
    src = "metadata"
    if not s:  # Token-2022 coins have no Metaplex account: page the mint itself (capped)
        s, reached, _ = oldest_sigs(mint, 6)
        src = "mint" if reached else "mint-capped"
        if not reached:
            return {"src": src}
    first = s[-1]
    tx = get_tx(first["signature"])
    if not tx:
        return {"src": src}
    ks = keys_of(tx)
    return {"src": src, "payer": ks[0], "ts": first.get("blockTime"),
            "cluster_in_create": [NAME[k] for k in ks if k in NAME]}


# ---------- 2. funders ----------
def first_funder(addr, max_pages=FUND_PAGES):
    page, reached, pages = oldest_sigs(addr, max_pages)
    if not reached:
        return {"reached": False, "pages": pages}
    for s in reversed(page[-8:]):
        if s.get("err"):
            continue
        tx = get_tx(s["signature"])
        if not tx:
            continue
        meta = tx.get("meta") or {}
        ks = keys_of(tx)
        if addr not in ks:
            continue
        i = ks.index(addr)
        d = [(meta["postBalances"][j] - meta["preBalances"][j]) / 1e9 for j in range(len(ks))]
        if d[i] <= 0:
            continue
        j = min((j for j in range(len(ks)) if j != i), key=lambda j: d[j], default=None)
        if j is None or d[j] >= 0:
            continue
        return {"reached": True, "funder": ks[j], "sol": round(d[i], 3), "ts": s.get("blockTime"), "first_ts": page[-1].get("blockTime")}
    return {"reached": True, "funder": None, "first_ts": page[-1].get("blockTime")}


def balance(addr):
    r = cw.rpc("getBalance", [addr]) or {}
    return round((r.get("value") or 0) / 1e9, 2)


# ---------- 3. transfers ----------
def transfers(addr, n):
    out = defaultdict(lambda: [0, 0.0])  # counterparty -> [count, net SOL to us]
    s = sigs(addr, limit=min(n, 1000))
    span = (s[-1].get("blockTime"), s[0].get("blockTime")) if s else (None, None)
    seen = 0
    for x in s:
        if late():
            break
        if x.get("err"):
            continue
        tx = get_tx(x["signature"])
        if not tx:
            continue
        seen += 1
        meta = tx.get("meta") or {}
        ks = keys_of(tx)
        if addr not in ks:
            continue
        i = ks.index(addr)
        own_tok = [b for b in (meta.get("preTokenBalances") or []) + (meta.get("postTokenBalances") or [])
                   if b.get("owner") == addr and b.get("mint") != WSOL]
        if own_tok:
            continue  # a swap, not a plain transfer
        d = [(meta["postBalances"][j] - meta["preBalances"][j]) / 1e9 for j in range(len(ks))]
        if abs(d[i]) < 0.01:
            continue
        if d[i] > 0:
            j = min((j for j in range(len(ks)) if j != i), key=lambda j: d[j])
        else:
            j = max((j for j in range(len(ks)) if j != i), key=lambda j: d[j])
        out[ks[j]][0] += 1
        out[ks[j]][1] += d[i]
    return out, seen, span


def main():
    mints = load_mints()
    print(f"MINTS {len(mints)}  (Bqj8 coin study + paper-copy buys by cluster wallets)")
    curve = curve_creators(list(mints))
    print(f"bonding-curve creators read for {len(curve)} coins")
    rows = []
    for k, (m, info) in enumerate(mints.items()):
        if late():
            print("deadline: stopped creator lookups at", k)
            break
        ct = create_tx_info(m) or {}
        creator = curve.get(m) or ct.get("payer")
        rows.append({"mint": m, "sym": info["sym"], "dex": info["dex"], "buyers": sorted(info["buyers"]),
                     "curve_creator": curve.get(m), "create_payer": ct.get("payer"), "src": ct.get("src"),
                     "created": ct.get("ts"), "cluster_in_create": ct.get("cluster_in_create") or [],
                     "creator": creator})
        print("COIN " + json.dumps(rows[-1]))
    known = [r for r in rows if r["creator"]]
    cnt = Counter(r["creator"] for r in known)
    print(f"\nCREATORS: found for {len(known)} of {len(rows)} coins; {len(cnt)} different creators")
    for a, n in cnt.most_common(15):
        print(f"  {a}  {n} coins")
    hits = [r for r in known if r["creator"] in NAME or (r["create_payer"] in NAME)]
    print(f"coins created by a cluster wallet: {len(hits)}")
    for r in hits:
        print("  ", r["mint"], short(r["creator"]), short(r["create_payer"]))
    bund = [r for r in rows if r["cluster_in_create"]]
    print(f"coins where a cluster wallet is inside the create transaction: {len(bund)}")
    for r in bund:
        print("  ", r["mint"], r["cluster_in_create"])
    diff = [r for r in rows if r["curve_creator"] and r["create_payer"] and r["curve_creator"] != r["create_payer"]]
    print(f"coins where the create tx payer differs from the curve creator: {len(diff)}")

    # funders
    print("\nFUNDERS")
    fund = {}
    targets = list(CLUSTER.values()) + [a for a, n in cnt.most_common(20) if n >= 2 and a not in NAME]
    for a in targets:
        if late():
            break
        f = first_funder(a)
        fund[a] = f
        print("FUND " + json.dumps({"wallet": a, "name": short(a), **f}))
    lvl2 = {}
    for name, a in CLUSTER.items():
        f = fund.get(a) or {}
        up = f.get("funder")
        if up and up not in fund and up not in lvl2 and not late():
            lvl2[up] = first_funder(up, 20)
            lvl2[up]["balance"] = balance(up)
            print("FUND2 " + json.dumps({"wallet": up, "funds": name, **lvl2[up]}))
    by_funder = defaultdict(list)
    for a, f in fund.items():
        if f.get("funder"):
            by_funder[f["funder"]].append(short(a))
    print("shared first funders:")
    for fu, ws in by_funder.items():
        if len(ws) > 1 or fu in NAME or fu in cnt:
            print(f"  {fu} ({short(fu)}) funded {ws}")

    # transfers
    print("\nTRANSFERS")
    cp = {}
    for name, a in CLUSTER.items():
        if late():
            break
        t, seen, span = transfers(a, TRANSFER_TX)
        cp[name] = t
        top = sorted(t.items(), key=lambda kv: -abs(kv[1][1]))[:8]
        print(f"XFER {name}: {seen} tx read, span {span}, {len(t)} counterparties")
        for c, (n, net) in top:
            print(f"   {c} ({short(c)})  {n} transfers  net {net:+.3f} SOL to {name}")
    who = defaultdict(set)
    for name, t in cp.items():
        for c in t:
            who[c].add(name)
    print("counterparties shared by 2+ cluster wallets, or that are cluster wallets or creators:")
    for c, ns in who.items():
        if len(ns) > 1 or c in NAME or c in cnt:
            print(f"  {c} ({short(c)}) with {sorted(ns)}  creator of {cnt.get(c, 0)} coins")
    print(f"\ndone in {(time.time() - T0) / 60:.1f} min")


if __name__ == "__main__":
    main()
