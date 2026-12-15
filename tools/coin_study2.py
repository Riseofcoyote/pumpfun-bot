"""Dec 15, part 2: Rock's chart idea. Bqj8 seems to buy coins that spiked hard, collapsed,
and are near the bottom. Read-only.

Takes the coins and copy results from tools/data/coin_study_dec15.jsonl (coin_study.py's
COIN lines) and adds, from the main pool's hourly and daily candles before the buy:
- drop from the all-time high (pool history), hours since that high
- how big the spike was: all-time high against the price 7 days before the high
- where the price sits between the low since the peak and the peak
- distance above the low of the last 24 h / 3 days
- average daily volume over the 7 days before, and daily volume ranges
Then quartile tables and train/test filters as in coin_study.py.
"""
import json
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw  # noqa: E402
import coin_study as cs  # noqa: E402


def ohlcv(pool, tf, before, limit=1000):
    d = cw.http(f"{cw.GT}/pools/{pool}/ohlcv/{tf}?aggregate=1&limit={limit}&before_timestamp={int(before)}", gap=2.2)
    lst = (((d or {}).get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
    return sorted(lst)


def main():
    coins = [json.loads(x) for x in open(os.path.join(os.path.dirname(__file__), "data", "coin_study_dec15.jsonl")) if x.strip()]
    info = cs.dex_info([c["mint"] for c in coins])
    out = []
    for c in coins:
        m, t0 = c["mint"], c["t0"]
        if m not in info:
            continue
        hours = ohlcv(info[m]["pair"], "hour", t0)  # up to 1000 hours before the buy
        days = ohlcv(info[m]["pair"], "day", t0, 400)
        hours = [r for r in hours if r[0] + 3600 <= t0]
        if len(hours) < 12:
            continue
        px = hours[-1][4]
        hist = days[:-1] + [[r[0], r[1], r[2], r[3], r[4], r[5]] for r in hours if not days or r[0] >= days[-1][0]]
        hi_r = max(hist, key=lambda r: r[2])
        ath, t_ath = hi_r[2], hi_r[0]
        f = c["f"]
        f["off_ath"] = px / ath - 1
        f["h_since_ath"] = (t0 - t_ath) / 3600
        before_peak = [r for r in hist if t_ath - 7 * 86400 <= r[0] < t_ath]
        base = min((r[3] for r in before_peak), default=None)
        f["spike_x"] = ath / base if base else None
        after = [r for r in hist if r[0] >= t_ath]
        low_after = min(r[3] for r in after)
        f["pos_since_peak"] = (px - low_after) / (ath - low_after) if ath > low_after else None
        f["above_low_since_peak"] = px / low_after - 1 if low_after else None
        for name, sec in (("above_low24h", 86400), ("above_low3d", 3 * 86400)):
            lo = min((r[3] for r in hours if r[0] >= t0 - sec), default=None)
            f[name] = px / lo - 1 if lo else None
        dvol = [r[5] for r in days if t0 - 8 * 86400 <= r[0] < t0 - 86400]
        f["dayvol7"] = statistics.mean(dvol) if dvol else None
        f["pool_days"] = (t0 - hist[0][0]) / 86400
        out.append(c)
        print("COIN2 " + json.dumps({"mint": m, "copy_pnl": c["copy_pnl"], **{k: f.get(k) for k in (
            "off_ath", "h_since_ath", "spike_x", "pos_since_peak", "above_low24h", "above_low3d", "vol24h", "dayvol7", "pool_days", "mcap_usd")}}), flush=True)

    def dist(k):
        v = sorted(c["f"][k] for c in out if c["f"].get(k) is not None)
        if not v:
            return "none"
        q = lambda p: v[min(len(v) - 1, int(len(v) * p))]
        return f"p10 {q(.1):.4g}  p25 {q(.25):.4g}  median {q(.5):.4g}  p75 {q(.75):.4g}  p90 {q(.9):.4g}  (n={len(v)})"
    print(f"\nDISTRIBUTIONS at Bqj8's buy ({len(out)} coins)")
    for k in ("vol24h", "dayvol7", "mcap_usd", "age_h", "pool_days", "off_ath", "h_since_ath", "spike_x",
              "pos_since_peak", "above_low_since_peak", "above_low24h", "above_low3d"):
        print(f"  {k:20} {dist(k)}")
    cs.FEATS[:] = ["off_ath", "h_since_ath", "spike_x", "pos_since_peak", "above_low_since_peak", "above_low24h",
                   "above_low3d", "dayvol7", "vol24h", "pool_days", "mcap_usd", "r1h", "r24h", "off_hi"]
    cs.analyse(out)


if __name__ == "__main__":
    main()
