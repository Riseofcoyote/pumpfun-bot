"""Rock's Dec 4 pick: daily trend holds on big Solana coins (paper only, read-only).
Coins found by name with GeckoTerminal search (deepest Solana pool whose base symbol matches), daily candles
(up to 1000 days). Signals use yesterday's close; trades at today's open; cost per side 0.5% (also 1%).
Strategies:
  sma20/sma50 per coin: hold while close > SMA, $150 slot per coin.
  rotate3: each Monday hold the top 3 coins by 30-day return that are above their 50-day SMA, else cash.
  sol50: SOL only, hold while above 50-day SMA.
Baselines: buy and hold each coin; equal-weight hold. Results split into first and second half of each history."""
import json, time, urllib.request, statistics, math
NAMES = ["SOL", "JUP", "RAY", "BONK", "WIF", "JTO", "PYTH", "ORCA", "TRUMP", "POPCAT", "RENDER", "W", "KMNO", "DRIFT", "PUMP", "MEW", "FARTCOIN", "MOODENG", "TNSR", "GRASS"]
def get(url):
    for i in range(6):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "research-script"})
            with urllib.request.urlopen(req, timeout=30) as r: d = json.load(r)
            time.sleep(2.4); return d
        except Exception as e:
            print("retry", url[45:95], repr(e)[:40], flush=True); time.sleep(8 * (i + 1))
    return None
pools = {}
for n in NAMES:
    d = get(f"https://api.geckoterminal.com/api/v2/search/pools?query={n}&network=solana&include=base_token")
    if not d: continue
    toks = {x["id"]: x["attributes"] for x in d.get("included", [])}
    best = None
    for p in d["data"]:
        a = p["attributes"]; bt = p["relationships"]["base_token"]["data"]["id"]
        if (toks.get(bt, {}).get("symbol") or "").upper() != n: continue
        q = (p["relationships"].get("quote_token") or {}).get("data", {}).get("id", "")
        liq = float(a.get("reserve_in_usd") or 0)
        if best is None or liq > best[0]: best = (liq, a["address"], a.get("pool_created_at"), a["name"])
    if best and best[0] > 200e3: pools[n] = best
print("pools: " + "; ".join(f"{n} {v[3]} liq ${v[0]/1e6:.1f}M since {str(v[2])[:10]}" for n, v in pools.items()), flush=True)
px = {}
for n, (liq, addr, _, _) in pools.items():
    d = get(f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{addr}/ohlcv/day?aggregate=1&limit=1000&currency=usd")
    if not d: continue
    rows = sorted(d["data"]["attributes"]["ohlcv_list"])
    rows = [r for r in rows if r[1] > 0 and r[4] > 0]
    # drop glitch days (open/close jump >5x vs neighbours)
    clean = []
    for r in rows:
        if clean and (r[4] / clean[-1][4] > 5 or r[4] / clean[-1][4] < 0.2): continue
        clean.append(r)
    if len(clean) >= 120: px[n] = clean
print("days per coin: " + ", ".join(f"{n} {len(v)}" for n, v in px.items()), flush=True)
def stats(name, eq, ntr):
    if len(eq) < 2: return
    rets = [eq[i] / eq[i - 1] - 1 for i in range(1, len(eq))]
    peak, mdd = eq[0], 0
    for v in eq: peak = max(peak, v); mdd = min(mdd, v / peak - 1)
    h = len(eq) // 2
    r1 = eq[h] / eq[0] - 1; r2 = eq[-1] / eq[h] - 1
    print(f"RESULT {name}: days {len(eq)}, return {eq[-1]/eq[0]*100-100:+.0f}%, first half {r1*100:+.0f}%, second half {r2*100:+.0f}%, "
          f"max drawdown {mdd*100:.0f}%, trades {ntr}", flush=True)
def per_coin(n, rows, sma, cost):
    cl = [r[4] for r in rows]; op = [r[1] for r in rows]
    eq, cash, units, ntr = [1.0], 1.0, 0.0, 0
    for i in range(sma, len(rows)):
        sig = cl[i - 1] > sum(cl[i - sma:i]) / sma
        if sig and units == 0: units = cash * (1 - cost) / op[i]; cash = 0; ntr += 1
        elif not sig and units > 0: cash = units * op[i] * (1 - cost); units = 0; ntr += 1
        eq.append(cash + units * cl[i])
    return eq, ntr
def hold(rows, start):
    return [r[4] / rows[start][1] for r in rows[start:]]
for cost in (0.005, 0.01):
    for sma in (20, 50):
        tot_end, tot_hold, wins = [], [], 0
        for n, rows in px.items():
            eq, ntr = per_coin(n, rows, sma, cost)
            hd = hold(rows, sma)
            if cost == 0.005: stats(f"{n} sma{sma} cost{cost}", eq, ntr)
            tot_end.append(eq[-1]); tot_hold.append(hd[-1]); wins += eq[-1] > hd[-1]
        print(f"RESULT ALL sma{sma} cost{cost}: {len(tot_end)} coins, $150 each -> trend ${sum(150*x for x in tot_end):.0f} vs buy-and-hold ${sum(150*x for x in tot_hold):.0f} "
              f"of ${150*len(tot_end)}; trend beat holding on {wins}; trend made money on {sum(x > 1 for x in tot_end)}", flush=True)
# rotation on a common calendar
days = sorted(set.intersection(*[set(r[0] for r in v) for v in px.values() if len(v) >= 365])) if any(len(v) >= 365 for v in px.values()) else []
univ = [n for n, v in px.items() if len(v) >= 365]
print("rotation coins", univ, "days", len(days), flush=True)
if days:
    idx = {n: {r[0]: r for r in px[n]} for n in univ}
    for cost in (0.005, 0.01):
        held, val, eq, ntr = set(), 1.0, [], 0
        alloc = {}
        for k in range(50, len(days)):
            t, tp = days[k], days[k - 1]
            if alloc:  # mark to market from yesterday close to today close
                pass
            if time.gmtime(t).tm_wday == 0:
                score = []
                for n in univ:
                    c = [idx[n][days[j]][4] for j in range(k - 50, k)]
                    if c[-1] > sum(c) / 50: score.append((c[-1] / c[-30] - 1, n))
                new = {n for _, n in sorted(score, reverse=True)[:3]}
                if new != held:
                    turnover = len(new ^ held) / max(1, 3)
                    val *= (1 - cost * turnover); ntr += len(new ^ held); held = new
            if held:
                r = statistics.mean(idx[n][t][4] / idx[n][tp][4] - 1 for n in held)
                val *= 1 + r / 3 * len(held) if len(held) < 3 else 1 + r
            eq.append(val)
        stats(f"rotate3 cost{cost}", eq, ntr)
    ew = [statistics.mean(idx[n][days[k]][4] / idx[n][days[50]][4] for n in univ) for k in range(50, len(days))]
    stats("equal-weight hold same coins", ew, 0)
if "SOL" in px:
    eq, ntr = per_coin("SOL", px["SOL"], 50, 0.005); stats("sol50 cost0.005", eq, ntr)
    stats("SOL buy and hold", hold(px["SOL"], 50), 1)
