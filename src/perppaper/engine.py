"""Paper tester: 15/30/60 min long/short signals on Hyperliquid perps.

Every 15 minutes, 60 s after the quarter hour, it reads Hyperliquid's public
market data for COINS (mark price, funding, open interest, 15 m candles) and
Polymarket's 15-minute "Up or Down" odds, and paper-opens one position per
(signal, coin, hold) that fires. Each closes at the mark price after its hold.
Net = side x return - round-trip taker cost - funding for the time held.
Results go to results.csv; report.txt compares signals and holds.

Signals (thresholds fixed, not fitted):
- rsi: RSI(14) on 15 m closes; above 70 short, below 30 long.
- funding: hourly funding above the 90th percentile of its trailing 7 days
  short (longs crowded), below the 10th long.
- funding_oi: funding as above, only while open interest rose over the last hour.
- rsi_funding: rsi and funding agree.
- poly: follow Polymarket's crowd, long if P(up) >= 0.55, short if <= 0.45.
- poly_fade: the opposite of poly.
- random: a coin flip at a 25% rate per check, the bar to beat.

Paper only: no key, no account, nothing is signed or sent.
Env: PERPPAPER_DATA_DIR (default trades/perppaper).
"""

from __future__ import annotations

import csv
import json
import logging
import logging.handlers
import os
import random
import statistics
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from utils.logger import install_secret_redaction

DATA = Path(os.environ.get("PERPPAPER_DATA_DIR", "trades/perppaper"))
HL = "https://api.hyperliquid.xyz/info"
GAMMA = "https://gamma-api.polymarket.com/events?slug={slug}"
COINS = ["BTC", "ETH", "SOL", "HYPE"]
POLY_SLUG = {"BTC": "btc", "ETH": "eth", "SOL": "sol"}
STEP_S = 900
OFFSET_S = 60
HOLDS_MIN = [15, 30, 60]
# Taker fee plus slippage, per side, as a fraction of notional.
COST_SIDE = 0.00045 + 0.0002
NOTIONAL_USD = 100.0
FUND_LOOK_H = 168
SIGNALS = ["rsi", "funding", "funding_oi", "rsi_funding", "poly", "poly_fade", "random"]
FIELDS = ["open_utc", "signal", "coin", "side", "hold_min", "entry", "exit", "ret_pct",
          "funding_pct", "net_pct", "net_usd", "why"]

logger = logging.getLogger("perppaper")


def http(url: str, body: dict | None = None, tries: int = 3) -> dict | list | None:
    """JSON from a GET (body None) or POST; None after `tries` failures."""
    data = json.dumps(body).encode() if body is not None else None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, data, {"Content-Type": "application/json",
                                                     "User-Agent": "perppaper/1"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as e:
            if i == tries - 1:
                logger.warning(f"[http] {url.split('?')[0]} failed: {e!r}")
                return None
            time.sleep(2 * (i + 1))
    return None


def rsi(closes: list[float], n: int = 14) -> float | None:
    """Wilder RSI of the last close; None with fewer than 2n closes."""
    if len(closes) < 2 * n:
        return None
    gain = loss = 0.0
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        g, lo = max(d, 0.0), max(-d, 0.0)
        if i <= n:
            gain += g / n
            loss += lo / n
        else:
            gain = (gain * (n - 1) + g) / n
            loss = (loss * (n - 1) + lo) / n
    return 100.0 if loss == 0 else 100 - 100 / (1 + gain / loss)


def market() -> dict[str, dict]:
    """coin -> {mark, funding (per hour), oi (coins)} for COINS; {} on failure."""
    res = http(HL, {"type": "metaAndAssetCtxs"})
    if not res or len(res) < 2:
        return {}
    out = {}
    for meta, ctx in zip(res[0]["universe"], res[1]):
        if meta["name"] in COINS and ctx.get("markPx"):
            out[meta["name"]] = {"mark": float(ctx["markPx"]), "funding": float(ctx["funding"]),
                                 "oi": float(ctx["openInterest"])}
    return out


def closes_15m(coin: str) -> list[float]:
    """Closes of the last ~100 completed 15 m candles."""
    end = int(time.time() * 1000)
    rows = http(HL, {"type": "candleSnapshot", "req": {"coin": coin, "interval": "15m",
                                                       "startTime": end - 101 * 900_000,
                                                       "endTime": end}})
    if not rows:
        return []
    return [float(r["c"]) for r in rows if int(r["T"]) < end]


def funding_hist(coin: str, start_ms: int) -> list[float]:
    """Hourly funding rates since start_ms, oldest first."""
    out, t = [], start_ms
    while True:
        rows = http(HL, {"type": "fundingHistory", "coin": coin, "startTime": t})
        if not rows:
            break
        out += [(int(r["time"]), float(r["fundingRate"])) for r in rows]
        nt = int(rows[-1]["time"]) + 1
        if len(rows) < 500 or nt <= t:
            break
        t = nt
    return [r for _, r in sorted(dict(out).items())]


def poly_up(coin: str, window_start: int) -> float | None:
    """Polymarket's P(up) for the 15-minute window starting at window_start (unix s)."""
    slug = POLY_SLUG.get(coin)
    if not slug:
        return None
    ev = http(GAMMA.format(slug=f"{slug}-updown-15m-{window_start}"))
    if not ev:
        return None
    try:
        m = ev[0]["markets"][0]
        outcomes = json.loads(m["outcomes"])
        prices = json.loads(m["outcomePrices"])
        return float(prices[[o.lower() for o in outcomes].index("up")])
    except (KeyError, IndexError, ValueError, TypeError):
        return None


class Paper:
    def __init__(self) -> None:
        self.positions: list[dict] = []
        self.funding: dict[str, list[float]] = {}
        self.oi_hist: dict[str, list[tuple[float, float]]] = {}
        self.rng = random.Random()
        self.poly_misses = 0
        self.load()

    def load(self) -> None:
        p = DATA / "state.json"
        if p.exists():
            st = json.loads(p.read_text())
            self.positions = st.get("positions", [])
            self.oi_hist = {k: [tuple(x) for x in v] for k, v in st.get("oi_hist", {}).items()}

    def save(self) -> None:
        tmp = DATA / "state.json.tmp"
        tmp.write_text(json.dumps({"positions": self.positions, "oi_hist": self.oi_hist}))
        tmp.replace(DATA / "state.json")

    def refresh_funding(self) -> None:
        start = int(time.time() * 1000) - (FUND_LOOK_H + 2) * 3600_000
        for coin in COINS:
            if coin not in self.funding:
                self.funding[coin] = funding_hist(coin, start)[-FUND_LOOK_H:]
                logger.info(f"[init] {coin} {len(self.funding[coin])} h of funding history")

    def funding_side(self, coin: str, rate: float) -> int:
        hist = self.funding.get(coin, [])
        if len(hist) < 48:
            return 0
        w = sorted(hist)
        if rate > w[int(0.9 * len(w))]:
            return -1
        if rate < w[int(0.1 * len(w))]:
            return 1
        return 0

    def oi_rising(self, coin: str, now: float) -> bool | None:
        old = [oi for t, oi in self.oi_hist.get(coin, []) if now - 3900 <= t <= now - 3300]
        cur = self.oi_hist.get(coin, [])
        if not old or not cur:
            return None
        return cur[-1][1] > old[0]

    def close_due(self, mk: dict[str, dict], now: float) -> None:
        keep = []
        for p in self.positions:
            if now < p["t_close"]:
                keep.append(p)
                continue
            m = mk.get(p["coin"])
            if not m:
                if now - p["t_close"] < 1800:
                    keep.append(p)
                    continue
                self.record(p, None, "no price")
                continue
            self.record(p, m["mark"], "time")
        self.positions = keep

    def record(self, p: dict, exit_px: float | None, why: str) -> None:
        if exit_px is None:
            ret = fpaid = net = 0.0
        else:
            ret = p["side"] * (exit_px / p["entry"] - 1)
            fpaid = p["side"] * p["funding"] * p["hold_min"] / 60
            net = ret - fpaid - 2 * COST_SIDE
        row = {"open_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(p["t0"])),
               "signal": p["signal"], "coin": p["coin"], "side": p["side"],
               "hold_min": p["hold_min"], "entry": p["entry"], "exit": exit_px,
               "ret_pct": round(ret * 100, 4), "funding_pct": round(fpaid * 100, 5),
               "net_pct": round(net * 100, 4), "net_usd": round(net * NOTIONAL_USD, 4), "why": why}
        path = DATA / "results.csv"
        new = not path.exists()
        with path.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            if new:
                w.writeheader()
            w.writerow(row)

    def check(self, now: float) -> None:
        mk = market()
        if not mk:
            logger.warning("[check] Hyperliquid market data unavailable; skipping")
            return
        self.close_due(mk, now)
        self.refresh_funding()
        window = int(now // STEP_S * STEP_S)
        opened = 0
        for coin, m in mk.items():
            hist = self.oi_hist.setdefault(coin, [])
            hist.append((now, m["oi"]))
            del hist[:-12]
            closes = closes_15m(coin)
            r = rsi(closes)
            rs = 0 if r is None else (-1 if r > 70 else (1 if r < 30 else 0))
            fs = self.funding_side(coin, m["funding"])
            oi_up = self.oi_rising(coin, now)
            pu = poly_up(coin, window)
            if coin in POLY_SLUG and pu is None:
                self.poly_misses += 1
            ps = 0 if pu is None else (1 if pu >= 0.55 else (-1 if pu <= 0.45 else 0))
            sides = {
                "rsi": rs,
                "funding": fs,
                "funding_oi": fs if oi_up else 0,
                "rsi_funding": rs if rs and rs == fs else 0,
                "poly": ps,
                "poly_fade": -ps,
                "random": self.rng.choice((-1, 1)) if self.rng.random() < 0.25 else 0,
            }
            rs_txt = "-" if r is None else f"{r:.1f}"
            pu_txt = "-" if pu is None else f"{pu:.2f}"
            logger.info(f"[check] {coin} mark {m['mark']:g} rsi {rs_txt} funding "
                        f"{m['funding'] * 100:+.4f}%/h side {fs:+d} oi_up {oi_up} "
                        f"poly_up {pu_txt}")
            for sig, side in sides.items():
                if not side:
                    continue
                for hold in HOLDS_MIN:
                    if any(p["signal"] == sig and p["coin"] == coin and p["hold_min"] == hold
                           for p in self.positions):
                        continue
                    self.positions.append({"t0": now, "t_close": now + hold * 60 - 5,
                                           "signal": sig, "coin": coin, "side": side,
                                           "hold_min": hold, "entry": m["mark"],
                                           "funding": m["funding"]})
                    opened += 1
            if self.funding.get(coin) is not None and int(now) % 3600 < STEP_S:
                self.funding[coin] = (self.funding[coin] + [m["funding"]])[-FUND_LOOK_H:]
        logger.info(f"[check] opened {opened}, open {len(self.positions)}, "
                    f"polymarket misses {self.poly_misses}")
        self.save()
        self.report()

    def report(self) -> None:
        path = DATA / "results.csv"
        if not path.exists():
            return
        with path.open() as f:
            rows = [r for r in csv.DictReader(f) if r["why"] == "time"]
        lines = [f"perppaper report {time.strftime('%Y-%m-%d %H:%M UTC', time.gmtime())}",
                 f"net after {2 * COST_SIDE:.2%} round trip, ${NOTIONAL_USD:.0f} notional "
                 "per trade; t above ~2 is worth a look", ""]
        for hold in HOLDS_MIN:
            lines.append(f"hold {hold} min")
            for sig in SIGNALS:
                nets = [float(r["net_pct"]) for r in rows
                        if r["signal"] == sig and int(r["hold_min"]) == hold]
                if not nets:
                    lines.append(f"  {sig:12s}     0 trades")
                    continue
                m = statistics.mean(nets)
                sd = statistics.pstdev(nets) or 1e-9
                win = sum(1 for x in nets if x > 0) / len(nets)
                lines.append(f"  {sig:12s} {len(nets):5d} trades  win {win:5.1%}  "
                             f"mean {m:+.3f}%  ${sum(nets) * NOTIONAL_USD / 100:+8.2f}  "
                             f"t {m / sd * len(nets) ** 0.5:+5.2f}")
            lines.append("")
        (DATA / "report.txt").write_text("\n".join(lines))

    def run(self) -> None:
        logger.warning(f"perppaper PAPER coins {COINS} holds {HOLDS_MIN} signals {SIGNALS}")
        while True:
            now = time.time()
            nxt = (now - OFFSET_S) // STEP_S * STEP_S + STEP_S + OFFSET_S
            time.sleep(max(1.0, nxt - now))
            try:
                self.check(time.time())
            except Exception:
                logger.exception("[check] failed")


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    install_secret_redaction()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = logging.handlers.RotatingFileHandler(DATA / "engine.log", maxBytes=5_000_000,
                                              backupCount=2)
    for h in (logging.StreamHandler(sys.stdout), fh):
        h.setFormatter(fmt)
        root.addHandler(h)
    if os.environ.get("PERPPAPER_ONCE"):
        p = Paper()
        p.check(time.time())
        return
    Paper().run()


if __name__ == "__main__":
    main()
