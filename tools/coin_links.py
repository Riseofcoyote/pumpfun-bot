"""Dec 14: what do the coins Bqj8 buys have in common? Read-only.

Rock: "Study the coins the copy wallet is buying, is there common links, common other
wallets holding. If so research them."
For each coin Bqj8 bought in the copy-paper events (Dec 10 onward):
  - traits at Bqj8's first buy: market cap (SOL, from its own fill), where it bought
    (pump.fun curve or PumpSwap), coin age (DexScreener pair creation), and Bqj8's result
  - creator wallet (pump.fun's public coin API, else none)
  - the wallets that traded the coin in the N transactions just before Bqj8's first buy
    (fee payer of each, with buy or sell and how many seconds before Bqj8)
Prints one COIN JSON line per coin; merge locally.
"""
import json, os, random, sys, time
from collections import defaultdict
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw

WALLET = os.environ.get("WALLET", "Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q")
SHARD, NSH = int(os.environ.get("SHARD", "0")), int(os.environ.get("NSHARDS", "1"))
NBEFORE = int(os.environ.get("NBEFORE", "60"))
T0 = time.time()

ev = sorted((json.loads(x) for x in open("prev/events.jsonl") if x.strip()), key=lambda e: e["slot"])
ev = [e for e in ev if e["wallet"] == WALLET]
mints = sorted({e["mint"] for e in ev})
random.Random(11).shuffle(mints)
mints = mints[SHARD::NSH]
print(f"{len(ev)} Bqj8 events, {len(mints)} coins in shard {SHARD}/{NSH}", flush=True)

ds = {}
for i in range(0, len(mints), 30):
    for p in cw.http("https://api.dexscreener.com/tokens/v1/solana/" + ",".join(mints[i:i + 30]), gap=1.0) or []:
        m = p["baseToken"]["address"]
        if m not in ds or (p.get("pairCreatedAt") or 9e15) < (ds[m].get("pairCreatedAt") or 9e15):
            ds[m] = {"pairCreatedAt": p.get("pairCreatedAt"), "fdv": p.get("fdv"), "dex": p.get("dexId"),
                     "symbol": p["baseToken"].get("symbol"), "liq": (p.get("liquidity") or {}).get("usd")}


def creator(m):
    for url in (f"https://frontend-api-v3.pump.fun/coins/{m}", f"https://frontend-api.pump.fun/coins/{m}"):
        d = cw.http(url, gap=0.5, tries=2)
        if isinstance(d, dict) and d.get("creator"):
            return d["creator"], d.get("created_timestamp")
    return None, None


def payer_delta(tx, m):
    msg = tx["transaction"]["message"]
    keys = msg["accountKeys"]
    payer = keys[0]["pubkey"] if isinstance(keys[0], dict) else keys[0]
    meta = tx.get("meta") or {}
    pre = sum(float((b.get("uiTokenAmount") or {}).get("uiAmount") or 0) for b in meta.get("preTokenBalances") or []
              if b.get("mint") == m and b.get("owner") == payer)
    post = sum(float((b.get("uiTokenAmount") or {}).get("uiAmount") or 0) for b in meta.get("postTokenBalances") or []
               if b.get("mint") == m and b.get("owner") == payer)
    sol = ((meta.get("postBalances") or [0])[0] - (meta.get("preBalances") or [0])[0]) / 1e9
    return payer, post - pre, sol


for m in mints:
    if time.time() - T0 > 105 * 60:
        print("deadline", flush=True)
        break
    me = [e for e in ev if e["mint"] == m]
    buys = [e for e in me if e["side"] == "buy"]
    if not buys:
        continue
    b0 = buys[0]
    spent = -sum(e["sol"] for e in buys)
    got = sum(e["sol"] for e in me if e["side"] == "sell")
    held = sum(e["tokens"] for e in me)
    rec = {"mint": m, "sym": (ds.get(m) or {}).get("symbol"), "first_ts": b0["ts"], "dex": b0.get("dex"),
           "mcap_sol": round(b0["their_price"] * 1e9, 1), "buys": len(buys), "spent": round(spent, 3),
           "got": round(got, 3), "still_holds": held > 1e-6 * max(1.0, sum(e["tokens"] for e in buys)),
           "ds": ds.get(m)}
    pc = (ds.get(m) or {}).get("pairCreatedAt")
    rec["pair_age_min"] = round((b0["ts"] - pc / 1000) / 60, 1) if pc else None
    rec["creator"], ct = creator(m)
    if ct:
        rec["coin_age_min"] = round((b0["ts"] - ct / 1000) / 60, 1)
    sigs = cw.rpc("getSignaturesForAddress", [m, {"limit": NBEFORE, "before": b0["sig"]}]) or []
    pre = []
    for s in sigs:
        if s.get("err"):
            continue
        tx = cw.rpc("getTransaction", [s["signature"], {"encoding": "jsonParsed", "maxSupportedTransactionVersion": 0}])
        if not tx:
            continue
        try:
            payer, dtok, sol = payer_delta(tx, m)
        except Exception:
            continue
        side = "buy" if dtok > 0 else "sell" if dtok < 0 else "other"
        pre.append([payer, side, round(sol, 3), (b0["ts"] - (s.get("blockTime") or b0["ts"]))])
    rec["before"] = pre
    print("COIN " + json.dumps(rec), flush=True)
print("DONE", flush=True)
