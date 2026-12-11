"""Dec 11: test the PumpHunter idea on past data (Rock: "test the theory of pump hunter").

Idea under test: score live pump.fun coins at $50K-$500K market cap by how much their early
shape looks like past coins that went on to $10M+, and buy the high scorers (80%+).

Data: Erin-Blockchain/solana-pumpfun-launches (CC BY 4.0): 28,327 pump.fun launches,
Jul 27 - Sep 25 2026, every launch that had 25+ trades and ~$15K+ market cap at 15 minutes,
dead ones included. Features from the first 15 minutes; label = best price within 5 hours.

Steps
1. Cohort: market cap at 15 minutes between $50K and $500K.
2. Split by time: first 60% train, last 40% test (no peeking).
3. Runner profile = average standardized feature vector of train coins that peaked at $10M+
   (falls back to $1M+ if too few). Score = similarity to that profile, as a 0-100 percentile.
   Also a stronger model (logistic regression on the same features) as an upper bound.
4. Test: high scorers (80+) vs every coin in the band: share that reached $1M / $10M, peak multiple.
5. Trade replay on 1-minute candles (GeckoTerminal) for high scorers and a random sample:
   buy 1 or 2 minutes after the 15-minute mark at the next bar's open, pay 1.25% fee + 1.5%
   slippage + ~0.4% priority fee each side, exits: hold 5 h, +100%/-50%, 3x/-50%, 60 min.
Read-only. No keys, no trades.
"""
import csv
import io
import json
import math
import os
import random
import sys
import time
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw  # noqa: E402

URL = "https://raw.githubusercontent.com/Erin-Blockchain/solana-pumpfun-launches/main/solana_launches_public.csv"
SIDE_COST = 0.0125 + 0.015 + 0.004
N_REPLAY = int(os.environ.get("N_REPLAY", "160"))
random.seed(7)
SHARD = int(os.environ.get("SHARD", "-1"))

raw = urllib.request.urlopen(urllib.request.Request(URL, headers={"User-Agent": "curl/8"}), timeout=120).read()
rows = list(csv.DictReader(io.StringIO(raw.decode())))
print(f"{len(rows)} launches; columns: {list(rows[0].keys())}", flush=True)


def f(r, k, d=0.0):
    try:
        v = float(r.get(k, d))
        return v if math.isfinite(v) else d
    except Exception:  # noqa: BLE001
        return d


coh = []
for r in rows:
    mc = f(r, "price_15") * 1e9
    if 50_000 <= mc <= 500_000:
        r["_mc"] = mc
        r["_peak"] = f(r, "best_price_5h") * 1e9
        r["_t"] = int(f(r, "launch_unix"))
        coh.append(r)
coh.sort(key=lambda r: r["_t"])
print(f"cohort $50K-$500K at 15 min: {len(coh)}", flush=True)
for lab in (1e6, 1e7):
    k = sum(r["_peak"] >= lab for r in coh)
    print(f"  peaked at ${lab/1e6:.0f}M+ within 5 h: {k} ({100*k/len(coh):.2f}%)", flush=True)


def feats(r):
    t5, t10, t15 = f(r, "trades_5"), f(r, "trades_10"), f(r, "trades_15")
    v5, v15 = f(r, "vol_5"), f(r, "vol_15")
    b15, s15 = f(r, "buys_15"), f(r, "sells_15")
    bv, sv = f(r, "buy_vol_15"), f(r, "sell_vol_15")
    return [
        math.log(r["_mc"]),
        math.log1p(v15), math.log1p(t15), math.log1p(f(r, "avg_15")),
        math.log1p(f(r, "growth_10")), math.log1p(f(r, "growth_15")),
        b15 / max(b15 + s15, 1), bv / max(bv + sv, 1),
        math.log1p(max(t15 - t10, 0)) - math.log1p(t5),   # late-trade momentum
        math.log1p(max(v15 - f(r, "vol_10"), 0)) - math.log1p(v5),
        math.log1p(f(r, "buys_15") - f(r, "buys_5") if f(r, "buys_15") > f(r, "buys_5") else 0),
    ]


X = [feats(r) for r in coh]
cut = int(len(coh) * 0.6)
tr, te = list(range(cut)), list(range(cut, len(coh)))
d = len(X[0])
mu = [sum(X[i][j] for i in tr) / len(tr) for j in range(d)]
sd = [max((sum((X[i][j] - mu[j]) ** 2 for i in tr) / len(tr)) ** 0.5, 1e-9) for j in range(d)]
Z = [[(x[j] - mu[j]) / sd[j] for j in range(d)] for x in X]

lab = 1e7
runners = [i for i in tr if coh[i]["_peak"] >= lab]
if len(runners) < 15:
    lab = 1e6
    runners = [i for i in tr if coh[i]["_peak"] >= lab]
print(f"runner profile from {len(runners)} train coins that peaked at ${lab/1e6:.0f}M+", flush=True)
cen = [sum(Z[i][j] for i in runners) / len(runners) for j in range(d)]


def sim(z):
    return -sum((z[j] - cen[j]) ** 2 for j in range(d)) ** 0.5


train_sims = sorted(sim(Z[i]) for i in tr)


def pct(v, ref):
    lo, hi = 0, len(ref)
    while lo < hi:
        m = (lo + hi) // 2
        if ref[m] <= v:
            lo = m + 1
        else:
            hi = m
    return 100 * lo / len(ref)


# logistic regression (upper bound) on $1M+ label, trained on train only
y = [1.0 if coh[i]["_peak"] >= 1e6 else 0.0 for i in range(len(coh))]
w = [0.0] * (d + 1)
for ep in range(300):
    g = [0.0] * (d + 1)
    for i in tr:
        p = 1 / (1 + math.exp(-(w[0] + sum(w[j + 1] * Z[i][j] for j in range(d)))))
        e = p - y[i]
        g[0] += e
        for j in range(d):
            g[j + 1] += e * Z[i][j]
    w = [w[k] - 0.5 * g[k] / len(tr) - (0.001 * w[k] if k else 0) for k in range(d + 1)]
lr = lambda z: w[0] + sum(w[j + 1] * z[j] for j in range(d))  # noqa: E731
train_lr = sorted(lr(Z[i]) for i in tr)

for i in range(len(coh)):
    coh[i]["_score"] = pct(sim(Z[i]), train_sims)
    coh[i]["_lr"] = pct(lr(Z[i]), train_lr)


def summ(name, idx):
    if not idx:
        print(f"{name}: none", flush=True)
        return
    n = len(idx)
    m1 = sum(coh[i]["_peak"] >= 1e6 for i in idx)
    m10 = sum(coh[i]["_peak"] >= 1e7 for i in idx)
    mult = sorted(coh[i]["_peak"] / coh[i]["_mc"] for i in idx)
    x2 = sum(m >= 2 for m in mult)
    print(f"{name:34s} n={n:5d}  $1M+ {100*m1/n:5.2f}%  $10M+ {100*m10/n:5.2f}%  "
          f"2x+ {100*x2/n:5.1f}%  median peak x{mult[n//2]:.2f}", flush=True)


print("\n=== TEST period (last 40%), peak within 5 h ===", flush=True)
summ("all coins in band (random pick)", te)
for th in (50, 80, 90, 95):
    summ(f"lookalike score {th}+", [i for i in te if coh[i]["_score"] >= th])
for th in (80, 95):
    summ(f"stronger model score {th}+", [i for i in te if coh[i]["_lr"] >= th])
print("feature weights (stronger model):", [round(v, 2) for v in w], flush=True)

# ---- trade replay on candles ----
solusd = cw.sol_usd()


def bars(mint, t0, t1):
    pools = (cw.http(f"{cw.GT}/tokens/{mint}/pools?page=1", gap=2.2) or {}).get("data") or []
    out = {}
    for p in pools[:2]:
        a = p["attributes"]["address"]
        js = cw.http(f"{cw.GT}/pools/{a}/ohlcv/minute?aggregate=1&before_timestamp={t1}&limit=330&currency=usd&token=base",
                     gap=2.2) or {}
        for b in ((js.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []:
            ts = int(b[0])
            if t0 <= ts <= t1 and (ts not in out or b[5] > out[ts][5]):
                out[ts] = b
    return [out[k] for k in sorted(out)]


def trade(bs, entry_t, rule):
    after = [b for b in bs if b[0] >= entry_t]
    if not after:
        return None
    px = after[0][1] * (1)  # next bar open
    if px <= 0:
        return None
    tp, sl, tmax = rule
    for b in after:
        if tmax and b[0] - after[0][0] >= tmax:
            return b[1] / px
        if sl and b[3] <= px * (1 + sl):
            return 1 + sl
        if tp and b[2] >= px * (1 + tp):
            return 1 + tp
    return after[-1][4] / px


RULES = {"hold 5 h": (None, None, None), "+100% / -50%": (1.0, -0.5, None),
         "3x / -50%": (2.0, -0.5, None), "sell after 60 min": (None, None, 3600)}

top = [i for i in te if coh[i]["_score"] >= 80]
if SHARD >= 0:
    rte, rtop = te[:], top[:]
    random.Random(99).shuffle(rte)
    random.Random(99).shuffle(rtop)
    rnd = rte[SHARD * N_REPLAY:(SHARD + 1) * N_REPLAY]
    top = rtop[SHARD * N_REPLAY:(SHARD + 1) * N_REPLAY]
else:
    rnd = random.sample(te, min(N_REPLAY, len(te)))
    top = random.sample(top, min(N_REPLAY, len(top)))
per = {}
res = {}
t0 = time.time()
for grp, idx in (("lookalike 80+", top), ("random in band", rnd)):
    res[grp] = {(rk, dl): [] for rk in RULES for dl in (60, 120)}
    got = 0
    for n, i in enumerate(idx):
        r = coh[i]
        lt = r["_t"] - r["_t"] % 60
        bs = bars(r["token"], lt, lt + 5 * 3600 + 60)
        if len(bs) < 3:
            continue
        # sanity: candle price near the dataset's 15-min price
        near = [b for b in bs if abs(b[0] - (lt + 840)) <= 120]
        if near and not (0.33 < near[-1][4] / f(r, "price_15") < 3):
            continue
        got += 1
        for rk, rule in RULES.items():
            for dl in (60, 120):
                m = trade(bs, lt + 900 + dl, rule)
                if m is not None:
                    v = m * (1 - SIDE_COST) * (1 - SIDE_COST) - 1
                    res[grp][(rk, dl)].append(v)
                    per.setdefault(grp, {}).setdefault(r["token"], {})[f"{rk}|{dl}"] = round(v, 4)
        if n % 20 == 0:
            print(f"  {grp}: {n}/{len(idx)} coins, {got} with candles, {int(time.time()-t0)} s", flush=True)
    print(f"{grp}: {got} of {len(idx)} coins had usable candles", flush=True)


def boot(xs, k=2000):
    ms = sorted(sum(random.choice(xs) for _ in xs) / len(xs) for _ in range(k))
    return ms[int(0.025 * k)], ms[int(0.975 * k)]


print(f"\n=== TRADE REPLAY (test period, cost {100*SIDE_COST:.2f}% a side) ===", flush=True)
summary = {}
for rk in RULES:
    for dl in (60, 120):
        for grp in res:
            xs = res[grp][(rk, dl)]
            if not xs:
                continue
            lo, hi = boot(xs)
            mean = sum(xs) / len(xs)
            win = sum(x > 0 for x in xs) / len(xs)
            print(f"{rk:18s} delay {dl//60} min  {grp:15s} n={len(xs):4d}  mean {100*mean:+7.1f}%  "
                  f"[95% {100*lo:+.1f} .. {100*hi:+.1f}]  win {100*win:4.1f}%  median {100*sorted(xs)[len(xs)//2]:+.1f}%",
                  flush=True)
            summary[f"{rk}|{dl}|{grp}"] = [len(xs), round(mean, 4), round(lo, 4), round(hi, 4), round(win, 3)]
print("SUMMARY " + json.dumps(summary), flush=True)
print("TRADES " + json.dumps(per), flush=True)
