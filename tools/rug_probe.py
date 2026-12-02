"""Read-only: which rug signals the coins a wallet traded carried, next to how each trade went.

Usage: rug_probe.py WALLET [SINCE_UTC] [MINT ...]
SINCE_UTC like 2026-12-01T14:00. Collects every mint the wallet's balance moved in
since then (or only the given mints) with its net SOL, then prints, per mint,
Jupiter's token audit, RugCheck's summary, the mint's authorities and extensions,
and top-holder concentration. Public endpoints only; moves no funds.
"""

import calendar
import json
import sys
import time
import urllib.error
import urllib.request

RPC = "https://api.mainnet-beta.solana.com"
SOL = "So11111111111111111111111111111111111111112"
UA = {"User-Agent": "pumpfun-bot-probe/1.0", "Content-Type": "application/json"}


def get(url: str) -> dict | list | None:
    req = urllib.request.Request(url, headers=UA)
    try:
        with urllib.request.urlopen(req, timeout=25) as r:  # noqa: S310
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return {"_http": e.code, "_body": e.read().decode()[:200]}
    except Exception as e:  # noqa: BLE001
        return {"_err": str(e)[:200]}


def rpc(method: str, params: list) -> dict | None:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    for i in range(4):
        try:
            req = urllib.request.Request(RPC, data=body, headers=UA)
            with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310
                return json.loads(r.read()).get("result")
        except Exception:  # noqa: BLE001
            time.sleep(2 + 3 * i)
    return None


def traded_mints(wallet: str, since: int) -> dict[str, dict]:
    """mint -> {sol: net SOL over its txs, first: unix time, txs: count}."""
    out: dict[str, dict] = {}
    before = None
    sigs: list[dict] = []
    while True:
        opts = {"limit": 200} | ({"before": before} if before else {})
        page = rpc("getSignaturesForAddress", [wallet, opts]) or []
        sigs += [s for s in page if (s.get("blockTime") or 0) >= since]
        if len(page) < 200 or (page[-1].get("blockTime") or 0) < since:
            break
        before = page[-1]["signature"]
    for s in reversed(sigs):
        if s.get("err"):
            continue
        tx = rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed",
                                                     "maxSupportedTransactionVersion": 0}])
        time.sleep(0.3)
        if not tx:
            continue
        meta, msg = tx["meta"], tx["transaction"]["message"]
        keys = [k["pubkey"] if isinstance(k, dict) else k for k in msg["accountKeys"]]
        if wallet not in keys:
            continue
        i = keys.index(wallet)
        sol = (meta["postBalances"][i] - meta["preBalances"][i]) / 1e9

        def bal(rows: list) -> dict[str, float]:
            return {b["mint"]: float(b["uiTokenAmount"]["uiAmountString"] or 0)
                    for b in rows or [] if b.get("owner") == wallet and b["mint"] != SOL}

        pre, post = bal(meta.get("preTokenBalances")), bal(meta.get("postTokenBalances"))
        moved = [m for m in set(pre) | set(post) if pre.get(m, 0) != post.get(m, 0)]
        for m in moved:
            r = out.setdefault(m, {"sol": 0.0, "first": s["blockTime"], "txs": 0, "held": 0.0})
            r["sol"] += sol / len(moved)
            r["txs"] += 1
            r["held"] = post.get(m, 0)
    return out


def jup_token(mint: str) -> dict:
    doc = get(f"https://lite-api.jup.ag/tokens/v2/search?query={mint}")
    if isinstance(doc, list):
        return next((t for t in doc if t.get("id") == mint), {})
    return {"_raw": str(doc)[:200]}


def rugcheck(mint: str) -> dict:
    doc = get(f"https://api.rugcheck.xyz/v1/tokens/{mint}/report/summary")
    return doc if isinstance(doc, dict) else {}


def mint_info(mint: str) -> dict:
    acc = rpc("getAccountInfo", [mint, {"encoding": "jsonParsed"}]) or {}
    val = (acc.get("value") or {})
    info = ((val.get("data") or {}).get("parsed") or {}).get("info") or {}
    exts = [e.get("extension") for e in info.get("extensions") or []]
    top = rpc("getTokenLargestAccounts", [mint]) or {}
    amounts = [float(a.get("uiAmountString") or 0) for a in (top.get("value") or [])]
    supply = float((((rpc("getTokenSupply", [mint]) or {}).get("value")) or {}).get("uiAmountString") or 0)
    share = [round(a / supply, 3) for a in amounts[:5]] if supply else []
    return {"program": val.get("owner", "")[:8], "mintAuth": info.get("mintAuthority"),
            "freezeAuth": info.get("freezeAuthority"), "ext": exts, "top5_share": share,
            "top10_sum": round(sum(amounts[:10]) / supply, 3) if supply else None}


def main() -> None:
    wallet = sys.argv[1]
    since_s = sys.argv[2] if len(sys.argv) > 2 else "2026-12-01T14:00"
    since = calendar.timegm(time.strptime(since_s, "%Y-%m-%dT%H:%M"))
    given = sys.argv[3:]
    trades = traded_mints(wallet, since) if not given else {m: {} for m in given}
    print(f"{len(trades)} mints traded by {wallet[:6]} since {since_s}")
    for mint, t in sorted(trades.items(), key=lambda kv: kv[1].get("first", 0)):
        j = jup_token(mint)
        rc = rugcheck(mint)
        mi = mint_info(mint)
        when = time.strftime("%m-%d %H:%M", time.gmtime(t["first"])) if t.get("first") else "?"
        print(f"\n== {j.get('symbol', '?')} {mint} first {when} net {t.get('sol', 0):+.4f} SOL "
              f"txs {t.get('txs')} still held {t.get('held')}")
        audit = j.get("audit") or {}
        print(f"  JUP verified {j.get('isVerified')} tags {j.get('tags')} organic {j.get('organicScore')} "
              f"{j.get('organicScoreLabel')} holders {j.get('holderCount')} liq {j.get('liquidity')} "
              f"mcap {j.get('mcap')} created {j.get('createdAt')} launchpad {j.get('launchpad')}")
        print(f"  JUP audit {json.dumps(audit)[:400]}")
        print(f"  JUP keys {sorted(j)[:60]}")
        for w in ("stats1h", "stats24h"):
            st = j.get(w) or {}
            print(f"  JUP {w} " + json.dumps({k: st.get(k) for k in (
                "priceChange", "buyVolume", "sellVolume", "numBuys", "numSells", "numTraders",
                "numOrganicBuyers", "numNetBuyers", "holderChange", "liquidityChange")}))
        risks = [(r.get("name"), r.get("level"), r.get("score")) for r in rc.get("risks") or []]
        print(f"  RUGCHECK score {rc.get('score')} norm {rc.get('score_normalised')} "
              f"lpLocked {rc.get('lpLockedPct')} risks {risks} {rc.get('_http') or ''}")
        print(f"  MINT {json.dumps(mi)}")
        time.sleep(1)


if __name__ == "__main__":
    main()
