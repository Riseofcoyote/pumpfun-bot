"""Paper shadow of the live hourly trader: the same coins, several rules side by side.

Every hour it reads the same GeckoTerminal trending snapshot hourlive uses,
verifies coins with hourlive's own checks (Jupiter record, organic score, age,
holders, Token-2022 extensions) in 24 h volume order, and paper-buys under each
variant in VARIANTS. Fills are Jupiter quotes for PAPER_SOL in and the whole
position out, plus FIXED_COST_SOL per round trip for network and priority fees.
Each variant's results go to results.csv; report.txt compares them.

The point is to tell whether hourlive's pick (the biggest hourly gainer among
the top 3 verified coins by volume) beats a random verified coin, and which hold
and exit rules do best, faster than one live trade an hour can.

Paper only: no key is loaded, nothing is signed or sent. hourlive.engine and
farmlive.engine read their live flags from the environment at import, so both
are forced off below before anything runs.

Env: HOURSHADOW_DATA_DIR (default trades/hourshadow), SOLANA_NODE_RPC_ENDPOINT.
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
from pathlib import Path

import farmlive.engine as fl
import hourlive.engine as hl
from trending import feeds
from utils.logger import install_secret_redaction

fl.ENABLED = False
hl.ENABLED = False

DATA = Path(os.environ.get("HOURSHADOW_DATA_DIR", "trades/hourshadow"))
ROUND_S = 3600
WATCH_EVERY = 60
PAPER_SOL = 0.25
# Two transactions' base and priority fees, in SOL per round trip.
FIXED_COST_SOL = 0.001
# Verified coins wanted per round: the top 3 for the live rule, the rest for the control.
WANT_VERIFIED = 8
# Verified pump.fun graduates wanted per round, and how deep in the volume order to look.
WANT_PUMP = 3
SCAN_DEPTH = 30

# name: (picker, take profit, stop loss, trail from peak, hold seconds). None disables.
VARIANTS: dict[str, tuple[str, float | None, float | None, float | None, int]] = {
    "live": ("top_h1", 0.60, 0.20, None, 3600),
    "live_hold": ("top_h1", None, None, None, 3600),
    "live_2h": ("top_h1", 0.60, 0.20, None, 7200),
    "live_trail": ("top_h1", None, 0.20, 0.10, 3600),
    "live_h1_5": ("top_h1_5", 0.60, 0.20, None, 3600),
    "top_vol": ("top_vol", 0.60, 0.20, None, 3600),
    "all3": ("all3", 0.60, 0.20, None, 3600),
    "low_h1": ("low_h1", 0.60, 0.20, None, 3600),
    "random": ("random", 0.60, 0.20, None, 3600),
    "pump_live": ("pump_top_h1", 0.60, 0.20, None, 3600),
    "pump_random": ("pump_random", 0.60, 0.20, None, 3600),
}
FIELDS = ["time_utc", "variant", "symbol", "mint", "h1", "vol24", "rank", "cost_sol", "exit_sol",
          "net_sol", "net_pct", "peak_pct", "held_min", "why"]

logger = logging.getLogger("hourshadow")


def is_pump(r: dict) -> bool:
    """A pump.fun coin: its pool is on PumpSwap or the mint has pump.fun's vanity suffix."""
    return r.get("dex") == "pumpswap" or str(r.get("mint", "")).endswith("pump")


def picks(name: str, top3: list[dict], verified: list[dict], rng: random.Random,
          pump: list[dict] | None = None) -> list[dict]:
    """Coins a picker buys this round.

    top3 and verified are the verified coins in 24 h volume order (all of any
    origin); pump is the verified pump.fun coins in the same order, at most WANT_PUMP.
    """
    pump = pump or []
    if name == "pump_top_h1":
        up = [r for r in pump if r["pc"].get("h1", 0.0) > 0]
        return [max(up, key=lambda r: r["pc"]["h1"])] if up else []
    if name == "pump_random":
        return [rng.choice(pump)] if pump else []
    up = [r for r in top3 if r["pc"].get("h1", 0.0) > 0]
    if name == "top_h1":
        return [max(up, key=lambda r: r["pc"]["h1"])] if up else []
    if name == "top_h1_5":
        best = max(up, key=lambda r: r["pc"]["h1"]) if up else None
        return [best] if best and best["pc"]["h1"] >= 0.05 else []
    if name == "top_vol":
        return top3[:1]
    if name == "all3":
        return list(top3)
    if name == "low_h1":
        return [min(top3, key=lambda r: r["pc"].get("h1", 0.0))] if top3 else []
    if name == "random":
        return [rng.choice(verified)] if verified else []
    raise ValueError(name)


class Shadow:
    def __init__(self) -> None:
        self.hl = hl.HourLive(None)  # used only for verify_token and quotes
        self.positions: list[dict] = []
        self.round_start = 0.0
        self.rng = random.Random()
        self.verdicts: dict[str, tuple[float, bool]] = {}

    def load(self) -> None:
        p = DATA / "state.json"
        if p.exists():
            st = json.loads(p.read_text())
            self.positions = st.get("positions", [])
            self.round_start = st.get("round_start", 0.0)

    def save(self) -> None:
        tmp = DATA / "state.json.tmp"
        tmp.write_text(json.dumps({"positions": self.positions, "round_start": self.round_start}))
        tmp.replace(DATA / "state.json")

    def verified(self, r: dict) -> bool:
        """hourlive's verify_token, cached for six hours per mint (it costs two lookups)."""
        hit = self.verdicts.get(r["mint"])
        if hit and time.time() - hit[0] < 6 * 3600:
            return hit[1]
        ok = self.hl.verify_token(r)
        self.verdicts[r["mint"]] = (time.time(), ok)
        return ok

    def sell_value(self, mint: str, tokens: int) -> float | None:
        q = self.hl.quote(mint, fl.SOL_MINT, tokens, fl.SELL_SLIPPAGE_BPS)
        return int(q["outAmount"]) / 1e9 if q else None

    def new_round(self, now: float) -> None:
        self.round_start = now
        self.save()
        snap = feeds.discover()
        if not snap:
            logger.warning("[round] empty trending snapshot")
            return
        trending = [r for r in snap.values() if any(k in r.get("ranks", {}) for k in hl.TREND_KEYS)]
        ranked = sorted(trending, key=lambda r: -r["vol"]["h24"])
        ok: list[dict] = []
        pump: list[dict] = []
        for i, r in enumerate(ranked[:SCAN_DEPTH]):
            need_any = len(ok) < WANT_VERIFIED and i < hl.MAX_VERIFY
            need_pump = len(pump) < WANT_PUMP and is_pump(r)
            if not (need_any or need_pump):
                if len(ok) >= WANT_VERIFIED and len(pump) >= WANT_PUMP:
                    break
                continue
            if self.verified(r):
                if need_any:
                    ok.append(r)
                if is_pump(r) and len(pump) < WANT_PUMP:
                    pump.append(r)
        top3 = ok[:3]
        logger.warning("[round] top 3: " + ", ".join(
            f"{r['symbol']} vol ${r['vol']['h24'] / 1e6:.1f}M h1 {r['pc'].get('h1', 0):+.1%}" for r in top3)
            + f"; {len(ok)} verified; pump.fun: "
            + (", ".join(f"{r['symbol']} h1 {r['pc'].get('h1', 0):+.1%}" for r in pump) or "none"))
        fills: dict[str, int | None] = {}
        for name, (picker, *_rest) in VARIANTS.items():
            for r in picks(picker, top3, ok, self.rng, pump):
                if r["mint"] not in fills:
                    q = self.hl.quote(fl.SOL_MINT, r["mint"], int(PAPER_SOL * 1e9), fl.BUY_SLIPPAGE_BPS)
                    fills[r["mint"]] = int(q["outAmount"]) if q else None
                tokens = fills[r["mint"]]
                if not tokens:
                    logger.warning(f"[{name}] {r['symbol']} no buy quote; skipped")
                    continue
                pool_list = pump if picker.startswith("pump") else ok
                rank = next((i + 1 for i, x in enumerate(pool_list) if x["mint"] == r["mint"]), 0)
                self.positions.append({
                    "variant": name, "symbol": r["symbol"], "mint": r["mint"], "tokens": tokens,
                    "t0": now, "h1": r["pc"].get("h1", 0.0), "vol24": r["vol"]["h24"], "rank": rank,
                    "peak": PAPER_SOL,
                })
        logger.warning(f"[round] {len(self.positions)} paper positions open")
        self.save()

    def close(self, pos: dict, value: float | None, why: str, now: float) -> None:
        exit_sol = value or 0.0
        net = exit_sol - PAPER_SOL - FIXED_COST_SOL
        row = {
            "time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(pos["t0"])),
            "variant": pos["variant"], "symbol": pos["symbol"], "mint": pos["mint"],
            "h1": round(pos["h1"], 4), "vol24": round(pos["vol24"]), "rank": pos["rank"],
            "cost_sol": PAPER_SOL, "exit_sol": round(exit_sol, 6), "net_sol": round(net, 6),
            "net_pct": round(net / PAPER_SOL, 5), "peak_pct": round(pos["peak"] / PAPER_SOL - 1, 5),
            "held_min": round((now - pos["t0"]) / 60, 1), "why": why,
        }
        path = DATA / "results.csv"
        new = not path.exists()
        with path.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=FIELDS)
            if new:
                w.writeheader()
            w.writerow(row)
        logger.info(f"[close] {pos['variant']} {pos['symbol']} {net / PAPER_SOL:+.2%} ({why})")

    def watch(self, now: float) -> None:
        values: dict[tuple[str, int], float | None] = {}
        keep = []
        for pos in self.positions:
            _, tp, sl, trail, hold = VARIANTS.get(pos["variant"], ("", None, None, None, 3600))
            key = (pos["mint"], pos["tokens"])
            if key not in values:
                values[key] = self.sell_value(*key)
            v = values[key]
            if v is None:
                pos["no_route"] = pos.get("no_route", 0) + 1
                if pos["no_route"] >= hl.RUG_NO_ROUTE_CHECKS:
                    self.close(pos, 0.0, "no sell route (rug)", now)
                    continue
                keep.append(pos)
                continue
            pos["no_route"] = 0
            pos["peak"] = max(pos["peak"], v)
            ret = v / PAPER_SOL - 1
            why = None
            if now - pos["t0"] >= hold:
                why = "time"
            elif tp is not None and ret >= tp:
                why = "take profit"
            elif sl is not None and ret <= -sl:
                why = "stop loss"
            elif trail is not None and pos["peak"] > PAPER_SOL and v <= pos["peak"] * (1 - trail):
                why = "trail"
            if why:
                self.close(pos, v, why, now)
            else:
                keep.append(pos)
        self.positions = keep
        self.save()

    def report(self) -> None:
        path = DATA / "results.csv"
        if not path.exists():
            return
        with path.open() as f:
            rows = list(csv.DictReader(f))
        by: dict[str, list[dict]] = {}
        for r in rows:
            by.setdefault(r["variant"], []).append(r)
        lines = [f"Hourly shadow (paper)  {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}",
                 f"{len(rows)} closed paper trades; {len(self.positions)} open; "
                 f"{PAPER_SOL} SOL each, Jupiter quotes in and out, {FIXED_COST_SOL} SOL fees per trade",
                 "",
                 f"  {'variant':11} {'n':>4} {'coins':>5} {'mean':>7} {'median':>7} {'win':>4} "
                 f"{'PF':>5} {'total SOL':>9} {'half1':>7} {'half2':>7}"]
        for name in VARIANTS:
            rs = by.get(name, [])
            if not rs:
                lines.append(f"  {name:11} {0:4d}")
                continue
            x = [float(r["net_pct"]) for r in rs]
            h = len(x) // 2
            wins = sum(v for v in x if v > 0)
            losses = -sum(v for v in x if v < 0)
            lines.append(
                f"  {name:11} {len(x):4d} {len({r['mint'] for r in rs}):5d} "
                f"{statistics.fmean(x) * 100:6.2f}% {statistics.median(x) * 100:6.2f}% "
                f"{sum(v > 0 for v in x) / len(x) * 100:3.0f}% {min(wins / losses if losses else 99, 99):5.2f} "
                f"{sum(float(r['net_sol']) for r in rs):+9.4f} "
                f"{(statistics.fmean(x[:h]) * 100 if h else 0):6.2f}% {statistics.fmean(x[h:]) * 100:6.2f}%")
        lines += ["", "live = what hourlive trades; random = a random verified coin, the bar to beat.",
                  "pump_live = the live rule on verified pump.fun coins only; pump_random its control.",
                  "Paper fills ignore buys that fail to land (about 1 in 4 live) and sell retries."]
        (DATA / "report.txt").write_text("\n".join(lines) + "\n")

    def run(self) -> None:
        logger.warning(f"hourshadow PAPER starting: {len(self.positions)} open, variants {list(VARIANTS)}")
        last_report = 0.0
        while True:
            now = time.time()
            try:
                self.watch(now)
                if now - self.round_start >= ROUND_S:
                    self.new_round(now)
                if now - last_report >= 600:
                    last_report = now
                    self.report()
                    logger.info(f"[status] open {len(self.positions)} "
                                f"next round in {max(0, ROUND_S - (now - self.round_start)) / 60:.0f} min")
            except Exception:  # noqa: BLE001
                logger.exception("[step] failed")
            time.sleep(WATCH_EVERY)


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    install_secret_redaction()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = logging.handlers.RotatingFileHandler(DATA / "engine.log", maxBytes=10_000_000, backupCount=3)
    for h in (logging.StreamHandler(sys.stdout), fh):
        h.setFormatter(fmt)
        root.addHandler(h)
    eng = Shadow()
    eng.load()
    eng.run()


if __name__ == "__main__":
    main()
