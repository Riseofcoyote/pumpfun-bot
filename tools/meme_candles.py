"""Rock Dec 7: find a winning Solana meme coin spot strategy, any timeframe. Paper only, read-only.
Fetch-only: prints daily (~183d), hourly (~41d) and 15-minute (~30d) candles for established Solana meme
coins so strategies can be tested offline. Caveat: the list is today's survivors (survivorship bias)."""
import json, time, urllib.request
SYMS = ["BONK","WIF","POPCAT","MEW","BOME","PNUT","GOAT","FARTCOIN","MOODENG","TRUMP","PENGU","CHILLGUY","MICHI",
        "PONKE","SLERF","MYRO","WEN","GIGA","RETARDIO","USELESS","MOTHER","SIGMA","LOCKIN","ZEREBRO","FWOG","SC",
        "HARAMBE","MUMU","ACT","GRIFFAIN","ALCH","TITCOIN","JELLYJELLY","PUMP","BUTTCOIN","NEET","UFD","HOUSE"]
G = "https://api.geckoterminal.com/api/v2/"
def get(u):
    for i in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(G + u, headers={"Accept": "application/json", "User-Agent": "research-script"}), timeout=30) as r:
                d = json.load(r)
            time.sleep(2.4); return d
        except Exception as e:
            if "404" in repr(e): return None
            print("retry", u[:80], repr(e)[:40], flush=True); time.sleep(8 * (i + 1))
    return None
for sym in SYMS:
    d = get(f"search/pools?query={sym}&network=solana&include=base_token")
    if not d: continue
    toks = {x["id"]: x["attributes"] for x in d.get("included", [])}
    best = None
    for p in d.get("data", []):
        a = p["attributes"]; bt = p["relationships"]["base_token"]["data"]["id"]
        if (toks.get(bt, {}).get("symbol") or "").upper() != sym: continue
        q = a["name"].split("/")[-1].strip().upper()
        if not (q.startswith("SOL") or q.startswith("USDC") or q.startswith("USDT")): continue
        liq = float(a.get("reserve_in_usd") or 0)
        if best is None or liq > best[0]: best = (liq, a["address"], float(a.get("fdv_usd") or 0), a.get("pool_created_at"))
    if not best or best[0] < 50000: print("SKIP", sym, best and best[0], flush=True); continue
    liq, pool, fdv, created = best
    out = {"sym": sym, "pool": pool, "liq": liq, "fdv": fdv, "created": created}
    for tf, path, pages in (("day", "ohlcv/day?aggregate=1", 1), ("hour", "ohlcv/hour?aggregate=1", 1), ("m15", "ohlcv/minute?aggregate=15", 3)):
        rows, before = {}, None
        for _ in range(pages):
            dd = get(f"networks/solana/pools/{pool}/{path}&limit=1000&currency=usd" + (f"&before_timestamp={before}" if before else ""))
            lst = (dd or {}).get("data", {}).get("attributes", {}).get("ohlcv_list", [])
            if not lst: break
            for x in lst: rows[x[0]] = x
            before = min(x[0] for x in lst)
        out[tf] = sorted(rows.values())
    meta = {k: v for k, v in out.items() if k not in ("day", "hour", "m15")}
    print("META " + json.dumps(meta), flush=True)
    for tf in ("day", "hour", "m15"):
        rows = out[tf]
        for j in range(0, len(rows), 80):  # short lines: the Actions log drops very long ones
            print("BARS " + json.dumps([sym, tf, [[int(x[0])] + [float("%.6g" % v) for v in x[1:]] for x in rows[j:j + 80]]]), flush=True)
