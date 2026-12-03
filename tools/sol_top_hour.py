"""Rock's question Dec 3: the hourly top-3-volume rules on established Solana coins (Solscan-style top coins)
instead of trending meme coins. Read-only, paper only, $150 a trade.

Universe: today's 250 highest-volume Solana pools on GeckoTerminal, one pool per coin, keeping coins with
FDV >= $50M whose pool is 60+ days old, no stablecoins. Hourly candles (up to ~41 days).
Rules each hour: rank coins by trailing 24h volume, take the top 3, buy the one with the highest positive
last-hour change at the next hour's open; TP +60%, SL -20% (stop checked first on the hour's low/high);
otherwise sell at that hour's close. Variants change the pool size and costs."""
import json, time, urllib.request, statistics
STABLE = {"USDC", "USDT", "PYUSD", "USDS", "USDG", "FDUSD", "USDE", "DAI", "EURC", "USD1", "USDH", "UXD", "SUSD", "USX", "USDY"}
def get(url):
    for i in range(6):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "research-script"})
            with urllib.request.urlopen(req, timeout=30) as r: d = json.load(r)
            time.sleep(2.4); return d
        except Exception as e:
            print("retry", url[45:90], repr(e)[:40], flush=True); time.sleep(8 * (i + 1))
    return None
now = time.time()
coins = {}
for page in range(1, 11):
    d = get(f"https://api.geckoterminal.com/api/v2/networks/solana/pools?sort=h24_volume_usd_desc&page={page}&include=base_token")
    if not d: continue
    toks = {x["id"]: x["attributes"] for x in d.get("included", [])}
    for p in d["data"]:
        a = p["attributes"]; bt = p["relationships"]["base_token"]["data"]["id"]
        sym = (toks.get(bt, {}).get("symbol") or a["name"].split("/")[0].strip()).upper()
        if sym in STABLE: continue
        fdv = float(a.get("fdv_usd") or 0); vol = float((a.get("volume_usd") or {}).get("h24") or 0)
        created = a.get("pool_created_at") or ""
        try: age_d = (now - time.mktime(time.strptime(created[:19], "%Y-%m-%dT%H:%M:%S"))) / 86400
        except Exception: age_d = 0
        if fdv < 50e6 or age_d < 60: continue
        if bt not in coins or vol > coins[bt]["vol"]:
            coins[bt] = {"sym": sym, "pool": a["address"], "fdv": fdv, "vol": vol, "age_d": round(age_d)}
print(f"universe {len(coins)} coins: " + ", ".join(f"{c['sym']}(${c['fdv']/1e6:.0f}M)" for c in sorted(coins.values(), key=lambda c: -c["fdv"])), flush=True)
series = {}
for bt, c in coins.items():
    d = get(f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{c['pool']}/ohlcv/hour?aggregate=1&limit=1000&currency=usd")
    if not d: continue
    rows = sorted(d["data"]["attributes"]["ohlcv_list"])
    if len(rows) > 200: series[c["sym"]] = {r[0]: r for r in rows}
print(f"candles for {len(series)} coins", flush=True)
hours = sorted({t for s in series.values() for t in s})
def sim(topk, cost, tp=0.6, sl=-0.2, minchg=0.0, exclude=()):
    out = []
    for i in range(24, len(hours) - 1):
        h, nxt = hours[i], hours[i + 1]
        cand = []
        for sym, s in series.items():
            if sym in exclude or h not in s or nxt not in s: continue
            v24 = sum(s[t][5] for t in hours[i - 23:i + 1] if t in s)
            o, cl = s[h][1], s[h][4]
            if o > 0: cand.append((v24, cl / o - 1, sym))
        top = sorted(cand, reverse=True)[:topk]
        pos = [x for x in top if x[1] > minchg]
        if not pos: continue
        _, chg, sym = max(pos, key=lambda x: x[1])
        _, o, hi, lo, cl, _v = series[sym][nxt]
        if o <= 0: continue
        if lo <= o * (1 + sl): r = sl
        elif hi >= o * (1 + tp): r = tp
        else: r = cl / o - 1
        out.append((nxt, sym, 150 * (1 - cost) * (1 + r) * (1 - cost) - 150, r))
    return out
def show(name, tr):
    if not tr: print(f"RESULT {name}: no trades"); return
    v = [x[2] for x in tr]; h = len(v) // 2
    days = {}
    for t, _, p, _ in tr: days[t // 86400] = days.get(t // 86400, 0) + p
    syms = {}
    for _, s, p, _ in tr: syms[s] = syms.get(s, 0) + p
    top = sorted(syms.items(), key=lambda kv: -kv[1])
    print(f"RESULT {name}: {len(v)} trades over {len(days)} days, win {sum(x > 0 for x in v)/len(v)*100:.0f} pct, sum ${sum(v):+.0f}, "
          f"mean ${statistics.mean(v):+.2f}, median ${statistics.median(v):+.2f}, halves ${sum(v[:h]):+.0f}/${sum(v[h:]):+.0f}, "
          f"days up {sum(x > 0 for x in days.values())}/{len(days)}, best coins {top[:3]}, worst {top[-3:]}", flush=True)
for cost in (0.005, 0.012):
    show(f"top3 cost{cost}", sim(3, cost))
    show(f"top3 noSOL cost{cost}", sim(3, cost, exclude=("SOL", "WSOL")))
    show(f"top5 cost{cost}", sim(5, cost))
    show(f"top10 cost{cost}", sim(10, cost))
    show(f"top3 chg>2pct cost{cost}", sim(3, cost, minchg=0.02))
# baseline: hold the highest-24h-volume coin each hour regardless of change
show("baseline top1 any change cost0.005", sim(1, 0.005, minchg=-1))
