"""v2: memes only, defined as pool <= 45 days old AND FDV under $50M (v1 let new pools of big coins in).
Rock Dec 4: can the paper tests cover Sui and Base? Read-only, paper only, $150 a trade.
Same hourly rule the Solana paper test used (Grokbot "Hall of Fame"): each hour rank coins by trailing 24h
volume, take the top K, buy the one with the highest positive last-hour change at the next hour's open;
TP +60%, SL -20% (stop checked first), else sell at that hour's close.
Universe per chain: today's top-volume pools (10 pages) + trending pools (5 pages), one pool per coin,
no stablecoins or majors. Two groups: memes (pool <= 45 days old) and established (pool 60+ days, FDV >= $50M).
Survivorship check: a bought pool whose candles end in that hour, more than 6h ago, with under $1k liquidity
now, is scored as a total loss (drained). Caveat: pools that died before today are not in the list at all."""
import json, time, urllib.request, statistics
STABLE = {"USDC", "USDT", "USDBC", "DAI", "USDS", "EURC", "USDE", "USD1", "AUSD", "BUCK", "FDUSD", "PYUSD", "USDY", "SUSDE", "WUSDC", "WUSDT", "USDSUI"}
MAJOR = {"WETH", "ETH", "CBBTC", "WBTC", "SUI", "HASUI", "AFSUI", "VSUI", "SPRING_SUI", "STSUI", "CBETH", "WSTETH", "RETH", "WEETH", "EZETH", "SOL", "LBTC", "TBTC", "XBTC"}
def get(url):
    for i in range(6):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "research-script"})
            with urllib.request.urlopen(req, timeout=30) as r: d = json.load(r)
            time.sleep(2.4); return d
        except Exception as e:
            if "404" in repr(e): return None
            print("retry", url[45:100], repr(e)[:40], flush=True); time.sleep(8 * (i + 1))
    return None
now = time.time()
def universe(net):
    coins = {}
    urls = [f"networks/{net}/pools?sort=h24_volume_usd_desc&page={p}&include=base_token" for p in range(1, 11)]
    urls += [f"networks/{net}/trending_pools?page={p}&include=base_token" for p in range(1, 11)]
    for u in urls:
        d = get("https://api.geckoterminal.com/api/v2/" + u)
        if not d: continue
        toks = {x["id"]: x["attributes"] for x in d.get("included", [])}
        for p in d["data"]:
            a = p["attributes"]; bt = p["relationships"]["base_token"]["data"]["id"]
            sym = (toks.get(bt, {}).get("symbol") or a["name"].split("/")[0].strip()).upper()
            if sym in STABLE or sym in MAJOR: continue
            if len(sym) > 1 and sym.endswith("C") and (toks.get(bt, {}).get("symbol") or "").endswith("c"): continue  # tokenized stocks
            fdv = float(a.get("fdv_usd") or 0); vol = float((a.get("volume_usd") or {}).get("h24") or 0)
            liq = float(a.get("reserve_in_usd") or 0)
            created = a.get("pool_created_at") or ""
            try: age_d = (now - time.mktime(time.strptime(created[:19], "%Y-%m-%dT%H:%M:%S"))) / 86400
            except Exception: age_d = 999
            if bt not in coins or vol > coins[bt]["vol"]:
                coins[bt] = {"sym": sym, "pool": a["address"], "fdv": fdv, "vol": vol, "liq": liq, "age_d": age_d}
    return coins
def sim(series, liqnow, topk, cost, tp=0.6, sl=-0.2, minchg=0.0):
    hours = sorted({t for s in series.values() for t in s})
    out = []
    for i in range(24, len(hours) - 1):
        h, nxt = hours[i], hours[i + 1]
        if nxt - h > 3600: continue
        cand = []
        for sym, s in series.items():
            if h not in s or nxt not in s: continue
            v24 = sum(s[t][5] for t in range(h - 23 * 3600, h + 1, 3600) if t in s)
            o, cl = s[h][1], s[h][4]
            if o > 0: cand.append((v24, cl / o - 1, sym))
        top = sorted(cand, reverse=True)[:topk]
        pos = [x for x in top if x[1] > minchg]
        if not pos: continue
        _, chg, sym = max(pos, key=lambda x: x[1])
        _, o, hi, lo, cl, _v = series[sym][nxt]
        if o <= 0: continue
        last = max(series[sym])
        drained = last == nxt and nxt < now - 6 * 3600 and liqnow[sym] < 1000
        if drained: r = -1.0
        elif lo <= o * (1 + sl): r = sl
        elif hi >= o * (1 + tp): r = tp
        else: r = cl / o - 1
        if hi > o * 20: continue  # bad price print
        out.append((nxt, sym, 150 * (1 - cost) * (1 + r) * (1 - cost) - 150, r, drained))
    return out
def show(name, tr):
    if not tr: print(f"RESULT {name}: no trades", flush=True); return
    v = [x[2] for x in tr]; h = len(v) // 2
    days = {}
    for t, _, p, _, _ in tr: days[t // 86400] = days.get(t // 86400, 0) + p
    syms = {}
    for _, s, p, _, _ in tr: syms[s] = syms.get(s, 0) + p
    top = sorted(syms.items(), key=lambda kv: -kv[1])
    print(f"RESULT {name}: {len(v)} trades over {len(days)} days, win {sum(x > 0 for x in v)/len(v)*100:.0f} pct, sum ${sum(v):+.0f}, "
          f"mean ${statistics.mean(v):+.2f}, median ${statistics.median(v):+.2f}, halves ${sum(v[:h]):+.0f}/${sum(v[h:]):+.0f}, "
          f"days up {sum(x > 0 for x in days.values())}/{len(days)}, drained {sum(x[4] for x in tr)}, "
          f"best {[(k, round(p)) for k, p in top[:3]]}, worst {[(k, round(p)) for k, p in top[-3:]]}", flush=True)
for net in ("base", "sui-network"):
    coins = universe(net)
    groups = {"small_memes": [c for c in coins.values() if c["age_d"] <= 45 and 0 < c["fdv"] < 50e6 and not c["sym"].startswith("CB")]}
    for g, cs in groups.items():
        print(f"UNIVERSE {net} {g} {len(cs)}: " + ", ".join(f"{c['sym']}" for c in sorted(cs, key=lambda c: -c['vol'])[:40]), flush=True)
    series, liqnow, grp = {}, {}, {}
    for g, cs in groups.items():
        for c in cs:
            d = get(f"https://api.geckoterminal.com/api/v2/networks/{net}/pools/{c['pool']}/ohlcv/hour?aggregate=1&limit=1000&currency=usd")
            if not d: continue
            rows = sorted(d["data"]["attributes"]["ohlcv_list"])
            if len(rows) < 12: continue
            key = c["sym"] + "~" + c["pool"][-4:]
            series[key] = {r[0]: r for r in rows}; liqnow[key] = c["liq"]; grp[key] = g
    print(f"CANDLES {net}: {len(series)} coins", flush=True)
    for g in groups:
        ss = {k: v for k, v in series.items() if grp[k] == g}
        if not ss: continue
        lq = {k: liqnow[k] for k in ss}
        for cost in (0.005, 0.012):
            show(f"{net} {g} top3 cost{cost}", sim(ss, lq, 3, cost))
            show(f"{net} {g} top5 cost{cost}", sim(ss, lq, 5, cost))
            show(f"{net} {g} top10 cost{cost}", sim(ss, lq, 10, cost))
        show(f"{net} {g} baseline top1 any change cost0.005", sim(ss, lq, 1, 0.005, minchg=-1))
