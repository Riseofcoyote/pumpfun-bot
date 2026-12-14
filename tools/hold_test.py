"""Dec 14: paper test of fixed hold times on one copied wallet (default Bqj8pSbj). Read-only.

Rock: "paper experiment this wallet holding say 60 seconds 90 seconds before sale, try
different time lengths". Uses the copy-paper events (the wallet's own buys and sells,
Dec 10 onward). Every wallet buy is a separate 0.25 SOL copy that enters 60 s after the
wallet's buy. Exit rules compared:
  follow   - sell when the wallet sells (first sell after our entry, +60 s), like the
             paper copy but selling the whole copy on the wallet's first sell
  hold H   - sell H seconds after entry, whatever the wallet does
  first H  - whichever comes first: the wallet's sell (+60 s) or H seconds
Prices: GeckoTerminal candles for the coin's most liquid pool, 15-second candles where
the API gives them, else 1-minute (then 60 s and 90 s holds both fall on the next
minute and are rough). A price at time t is the open of the first candle starting at
or after t. Costs per side as copy_paper_report: DEX fee, 1% slippage, 0.0008 SOL.
"""
import json, os, statistics, sys, time, random
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw

WALLET = os.environ.get("WALLET", "Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q")
EV = os.environ.get("EVENTS", "prev/events.jsonl")
SHARD, NSH = int(os.environ.get("SHARD", "0")), int(os.environ.get("NSHARDS", "1"))
STAKE, FIXED, SLIP = 0.25, 0.0008, 0.01
FEE = {"pumpfun": 0.0125, "pumpswap": 0.0125}
DELAY = 60
HOLDS = [int(x) for x in os.environ.get("HOLDS", "30,60,90,120,180,300,600,900").split(",")]
T0 = time.time()

ev = [json.loads(x) for x in open(EV) if x.strip()]
ev = sorted((e for e in ev if e["wallet"] == WALLET and e.get("ts")), key=lambda e: e["slot"])
mints = sorted({e["mint"] for e in ev})
random.Random(7).shuffle(mints)
mints = mints[SHARD::NSH]
print(f"wallet {WALLET[:8]}: {len(ev)} events, {len(mints)} coins in shard {SHARD}/{NSH}", flush=True)

pairs = cw.best_pairs(set(mints))


def get_rows(pool, a, b):
    for tf, agg, step in (("second", 15, 15), ("minute", 1, 60)):
        rows, before = [], int(b) + step
        while before > a:
            d = cw.http(f"{cw.GT}/pools/{pool}/ohlcv/{tf}?aggregate={agg}&limit=1000&before_timestamp={before}", gap=2.2, tries=4)
            lst = (((d or {}).get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
            if not lst:
                break
            rows += lst
            before = min(r[0] for r in lst)
            if len(lst) < 1000:
                break
        if rows:
            return sorted({r[0]: r for r in rows}.values()), step
    return [], 0


def px(rows, t):
    for r in rows:
        if r[0] >= t:
            return r[1], r[0]
    return None, None


out = []
for m in mints:
    if time.time() - T0 > 105 * 60:
        print("deadline, stopping", flush=True)
        break
    me = [e for e in ev if e["mint"] == m]
    buys = [e for e in me if e["side"] == "buy"]
    sells = [e for e in me if e["side"] == "sell"]
    if not buys or m not in pairs:
        continue
    pool, dex = pairs[m][0], (buys[0].get("dex") or "other")
    a = min(e["ts"] for e in me) - 120
    b = max(max(e["ts"] for e in me) + DELAY, max(e["ts"] for e in buys) + DELAY + max(HOLDS)) + 120
    rows, step = get_rows(pool, a, b)
    if not rows:
        continue
    fee = FEE.get(dex, 0.005)
    for bu in buys:
        te = bu["ts"] + DELAY
        pe, tpe = px(rows, te)
        if not pe or tpe - te > 3 * step:
            continue
        tok = (STAKE - FIXED) / (pe * (1 + fee + SLIP))
        nxt = [s["ts"] for s in sells if s["ts"] > bu["ts"]]
        ts_sell = nxt[0] + DELAY if nxt else None
        rec = {"mint": m[:6], "ts": bu["ts"], "step": step, "wallet_hold": (nxt[0] - bu["ts"]) if nxt else None}

        def pnl(tx):
            p, tp = px(rows, tx)
            if not p or tp - tx > 3 * step:
                return None
            return tok * p * (1 - fee - SLIP) - FIXED - STAKE

        rec["follow"] = pnl(ts_sell) if ts_sell else None
        for h in HOLDS:
            rec[f"hold{h}"] = pnl(te + h)
            rec[f"first{h}"] = pnl(min(te + h, ts_sell)) if ts_sell else rec[f"hold{h}"]
        out.append(rec)
    print(f"{m[:6]} {dex} step {step}s buys {len(buys)}", flush=True)

for r in out:
    print("ROW " + json.dumps(r))
print("DONE", len(out), flush=True)
