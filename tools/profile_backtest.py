"""Dec 15: pick coins ourselves with Bqj8's profile, no wallet to copy. Paper only, read-only.

Universe: PumpSwap pools GeckoTerminal lists today (by 24 h volume and by 24 h trades,
up to PAGES pages each). That only holds coins still alive today, so results lean
optimistic (survivors). For each pool: one-minute candles for the last ~2.5 days; every
5 minutes check the entry rule at that moment; when it matches, buy 0.25 SOL at the next
minute's open and exit by each exit rule; one open position per coin, 30 min wait after
an exit. Costs per side: 1.25% fee, 1% slippage, 0.0008 SOL.

Entry rules (all must hold at the check): RULES env, JSON list of {name, conds}, where a
cond is [feature, op, value]. Features as in coin_study.py: age_h, mcap_usd, r5m, r15m,
r1h, r4h, r24h, off_hi, range_pos, vol1h, vol24h, vol_surge, active_min_1h, vola1h.
"""
import json
import math
import os
import statistics
import sys
import time
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw  # noqa: E402

T0 = time.time()
DEADLINE = 95 * 60
GT = cw.GT
PAGES = int(os.environ.get("PAGES", "5"))
HIST_PAGES = int(os.environ.get("HIST_PAGES", "4"))
STAKE, FIXED, FEE, SLIP = 0.25, 0.0008, 0.0125, 0.01
COST = FEE + SLIP
RULES = json.loads(os.environ.get("RULES", "[]")) or [
    {"name": "rock: 12h+, $10k-$300k", "conds": [["age_h", ">=", 12], ["mcap_usd", ">=", 10000], ["mcap_usd", "<=", 300000]]},
]
EXITS = {"hold15m": ("hold", 900), "hold1h": ("hold", 3600), "hold2h": ("hold", 7200),
         "tp30_sl20_6h": ("tpsl", 0.30, -0.20, 21600), "tp50_sl25_6h": ("tpsl", 0.50, -0.25, 21600)}


def pools():
    dexes = []
    for page in (1, 2, 3):
        d = cw.http(f"{GT}/dexes?page={page}", gap=2.2) or {}
        for x in d.get("data") or []:
            nm = ((x.get("attributes") or {}).get("name") or "").lower()
            if "pump" in nm and ("swap" in nm or "amm" in nm):
                dexes.append(x["id"])
    print("PumpSwap dex ids on GeckoTerminal:", dexes)
    out = {}
    for dex in dexes[:1]:
        for sort in ("h24_volume_usd_desc", "h24_tx_count_desc"):
            for page in range(1, PAGES + 1):
                d = cw.http(f"{GT}/dexes/{dex}/pools?page={page}&sort={sort}", gap=2.2) or {}
                for p in d.get("data") or []:
                    a = p.get("attributes") or {}
                    try:
                        price = float(a.get("base_token_price_usd") or 0)
                        fdv = float(a.get("fdv_usd") or 0)
                    except ValueError:
                        continue
                    if price <= 0 or fdv <= 0:
                        continue
                    created = a.get("pool_created_at")
                    ct = time.mktime(time.strptime(created[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone if created else None
                    out[a["address"]] = {"supply": fdv / price, "created": ct, "name": a.get("name")}
    print(f"universe: {len(out)} pools")
    return out


def feat(rows, i, created, supply):
    """Features at the end of candle i (rows sorted, one-minute)."""
    t = rows[i][0] + 60
    px = rows[i][4]
    f = {"age_h": (t - created) / 3600 if created else None, "mcap_usd": px * supply}

    def back(sec):
        j = i - sec // 60
        return rows[j][4] if j >= 0 and rows[j][0] >= t - sec - 120 else None
    for name, sec in (("r5m", 300), ("r15m", 900), ("r1h", 3600), ("r4h", 14400), ("r24h", 86400)):
        p = back(sec)
        f[name] = px / p - 1 if p else None
    lo_i = max(0, i - 1439)
    day = rows[lo_i:i + 1]
    hi, lo = max(r[2] for r in day), min(r[3] for r in day)
    f["off_hi"] = px / hi - 1 if hi else None
    f["range_pos"] = (px - lo) / (hi - lo) if hi > lo else None
    last = [r for r in rows[max(0, i - 59):i + 1] if r[0] >= t - 3600]
    v1 = sum(r[5] for r in last)
    v24 = sum(r[5] for r in day if r[0] >= t - 86400)
    f["vol1h"], f["vol24h"] = v1, v24
    f["vol_surge"] = v1 / (v24 / 24) if v24 else None
    f["active_min_1h"] = sum(1 for r in last if r[5] > 0)
    rets = [math.log(b[4] / a[4]) for a, b in zip(last, last[1:]) if a[4] > 0 and b[4] > 0]
    f["vola1h"] = statistics.pstdev(rets) if len(rets) > 5 else None
    return f


def ok(f, conds):
    for k, op, x in conds:
        v = f.get(k)
        if v is None:
            return False
        if (op == ">=" and v < x) or (op == "<=" and v > x) or (op == "<" and v >= x) or (op == ">" and v <= x):
            return False
    return True


def exit_ret(rows, j, rule):
    """Buy at open of candle j; return (gross return, exit index)."""
    p0 = rows[j][1]
    t0 = rows[j][0]
    if rule[0] == "hold":
        for k in range(j, len(rows)):
            if rows[k][0] >= t0 + rule[1]:
                return rows[k][1] / p0 - 1, k
        return None, None
    _, tp, sl, cap = rule
    for k in range(j, len(rows)):
        if rows[k][0] >= t0 + cap:
            return rows[k][1] / p0 - 1, k
        if rows[k][3] / p0 - 1 <= sl:
            return sl, k
        if rows[k][2] / p0 - 1 >= tp:
            return tp, k
    return None, None


def net(g):
    return (STAKE - FIXED) * (1 + g) * (1 - COST) / (1 + COST) - FIXED - STAKE


def main():
    uni = pools()
    res = {r["name"]: defaultdict(list) for r in RULES}
    seen = 0
    for addr, info in uni.items():
        if time.time() - T0 > DEADLINE:
            print("deadline after", seen, "pools")
            break
        now = time.time()
        rows = cw.candles(addr, now - HIST_PAGES * 1000 * 60 + 3600, now)
        seen += 1
        if len(rows) < 300:
            continue
        # fill gaps: candles only exist for minutes with trades
        full, prev = [], None
        for r in rows:
            if prev:
                t = prev[0] + 60
                while t < r[0]:
                    full.append([t, prev[4], prev[4], prev[4], prev[4], 0.0])
                    t += 60
            full.append(r)
            prev = r
        rows = full
        cache = {}
        for rule in RULES:
            for ename, erule in EXITS.items():
                busy_until = -1
                for i in range(1440, len(rows) - 1, 5):
                    if i <= busy_until:
                        continue
                    f = cache.get(i)
                    if f is None:
                        f = cache[i] = feat(rows, i, info["created"], info["supply"])
                    if not ok(f, rule["conds"]):
                        continue
                    g, k = exit_ret(rows, i + 1, erule)
                    if g is None:
                        break
                    res[rule["name"]][ename].append((rows[i][0], addr, net(g)))
                    busy_until = k + 30
    print(f"\nRESULTS on {seen} pools, 0.25 SOL a trade, costs included")
    for rule in RULES:
        print(f"\n== {rule['name']}: {rule['conds']}")
        for ename in EXITS:
            xs = res[rule["name"]][ename]
            if not xs:
                print(f"   {ename:14} no trades")
                continue
            pn = [x[2] for x in xs]
            coins = len({x[1] for x in xs})
            xs.sort()
            h = len(xs) // 2
            a, b = sum(x[2] for x in xs[:h]), sum(x[2] for x in xs[h:])
            print(f"   {ename:14} trades {len(xs):4d} on {coins:3d} coins  win {100 * sum(1 for p in pn if p > 0) / len(pn):3.0f}%  "
                  f"total {sum(pn):+8.3f} SOL  per trade {sum(pn) / len(pn):+.4f}  first half {a:+.3f} second half {b:+.3f}")
    print(f"done in {(time.time() - T0) / 60:.1f} min")


if __name__ == "__main__":
    main()
