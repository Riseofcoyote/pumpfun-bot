"""Rock's question Dec 4: how long do Solana coins actually trend up? Same pools as sol_daily_trend.py.
Per coin over the last ~183 days: longest run of consecutive up days, longest stretch closing above the
20-day average, and median length of those stretches. Read-only."""
import json, time, urllib.request, statistics
POOLS = {}
def get(url):
    for i in range(6):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "research-script"})
            with urllib.request.urlopen(req, timeout=30) as r: d = json.load(r)
            time.sleep(2.4); return d
        except Exception as e:
            print("retry", repr(e)[:40], flush=True); time.sleep(8 * (i + 1))
    return None
NAMES = ["SOL", "JUP", "BONK", "JTO", "PYTH", "ORCA", "TRUMP", "KMNO", "PUMP", "MEW", "FARTCOIN", "MOODENG", "GRASS", "WIF", "RAY"]
for n in NAMES:
    d = get(f"https://api.geckoterminal.com/api/v2/search/pools?query={n}&network=solana&include=base_token")
    if not d: continue
    toks = {x["id"]: x["attributes"] for x in d.get("included", [])}
    best = None
    for p in d["data"]:
        a = p["attributes"]; bt = p["relationships"]["base_token"]["data"]["id"]
        if (toks.get(bt, {}).get("symbol") or "").upper() != n: continue
        created = a.get("pool_created_at") or "9999"
        liq = float(a.get("reserve_in_usd") or 0)
        if liq < 200e3: continue
        # prefer the oldest pool with real liquidity, so the history is long
        if best is None or created < best[0]: best = (created, a["address"], a["name"], liq)
    if best: POOLS[n] = best
for n, (created, addr, name, liq) in POOLS.items():
    d = get(f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{addr}/ohlcv/day?aggregate=1&limit=1000&currency=usd")
    if not d: continue
    rows = sorted(r for r in d["data"]["attributes"]["ohlcv_list"] if r[4] > 0)
    cl = []
    for r in rows:
        if cl and (r[4] / cl[-1] > 5 or r[4] / cl[-1] < 0.2): continue
        cl.append(r[4])
    if len(cl) < 60: print(f"{n}: only {len(cl)} days"); continue
    up, best_up = 0, 0
    for i in range(1, len(cl)):
        up = up + 1 if cl[i] > cl[i - 1] else 0; best_up = max(best_up, up)
    runs, cur = [], 0
    for i in range(20, len(cl)):
        if cl[i] > sum(cl[i - 20:i]) / 20: cur += 1
        elif cur: runs.append(cur); cur = 0
    if cur: runs.append(cur)
    upd = sum(1 for i in range(1, len(cl)) if cl[i] > cl[i - 1]) / (len(cl) - 1)
    print(f"STREAK {n} ({name}, since {created[:10]}): {len(cl)} days, change {cl[-1]/cl[0]*100-100:+.0f}%, up days {upd*100:.0f}%, "
          f"longest up-day run {best_up}, longest stretch above 20-day avg {max(runs) if runs else 0} days, "
          f"median stretch {statistics.median(runs) if runs else 0} days, stretches {len(runs)}", flush=True)
