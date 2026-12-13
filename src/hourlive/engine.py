"""Live hourly top-3 volume momentum trader (Rock's go-live of Duet's strategy).

Every 60 minutes a round starts: take GeckoTerminal's Solana trending pools
(5 m, 1 h and 6 h lists, majors and stables excluded), keep the 3 with the
highest 24 h volume that pass verify_token, and buy the one with the highest
positive 1 h change.

verify_token checks the mint itself before it can rank. The coins that rugged
us (FIGHT, MOTES, Grok AI, ONE, BUFFETTCOI) were one farm: 2-3.5 h old, wash-traded
into the top volume list, Jupiter organic score 0 and audit isSus, dev holding
~94%; the coins that traded cleanly (ZEC, CLAUDIA) were months old, Jupiter
verified, organic score 91-95. A failed lookup rejects the coin.
None of the 3 up over the hour skips the round. One position at a time, a
fixed size per trade. Take profit at +60%, stop loss at -20%, checked every
WATCH_EVERY seconds; whatever is still open sells when the round ends.

A TP or SL hit on DexScreener's price is confirmed with a fresh Jupiter sell
quote before acting, so a glitched print (a 2x tick on flat liquidity) cannot
trigger an exit. A stop with no route at all still sells.

A sell whose simulation is rejected re-quotes without the DEXes on the rejected
route, since one broken venue (ZEC's Whirlpool route, Custom 36) otherwise
fails every retry. A position still unsold after 5 closes is kept as stranded
and its sell retried at the start of each round.

A buy sent but not confirmed within farmlive's minute is kept as "limbo": its
signature and token balance are re-checked every step for LIMBO_S, and the
tokens are adopted as the round's position if they arrive, so a late landing
is never left held with no exit. No new buy starts while one is in limbo.

A rug (no sell route for RUG_NO_ROUTE_CHECKS checks, or a sell quote under
SELL_FLOOR of cost) pauses buying at once, Rock's rule: a loss is fine, a rug
is not. It logs "[rug-pause]" lines setting what the coin looked like when it was
bought (its Jupiter record, pool, round) beside what it looks like now, and
appends both to rugs.jsonl. Buying resumes only once HOURLIVE_RESUME_AFTER_RUG
names that coin's mint; the open position and stranded coins still exit.

Buying stops for good once this strategy's own P&L is HOURLIVE_MAX_LOSS_SOL or
worse: SOL from its sells minus SOL into its buys in trades.csv, with the open
position's cost added back (a stranded coin counts as lost). Open positions still
exit normally. It does not read the wallet balance, which the copy trader and
Rock's hand trades also move.

Swaps, signing and confirmation are farmlive's (Jupiter v0 transactions, plan
RPC). Env: HOURLIVE_DATA_DIR, HOURLIVE_ENABLED ("1" trades real funds,
anything else paper-trades: buys and sells are filled at Jupiter's quote, the
wallet and key are never touched, and P&L is logged as "[paper]"),
HOURLIVE_SIZE_SOL (default 0.25),
HOURLIVE_MAX_LOSS_SOL (default 0.5), SOLANA_PRIVATE_KEY,
SOLANA_NODE_RPC_ENDPOINT. The key is never logged.
"""

from __future__ import annotations

import asyncio
import calendar
import csv
import json
import logging
import logging.handlers
import os
import sys
import time
import urllib.parse
from pathlib import Path

import farmlive.engine as fl
from trending import feeds
from utils.logger import install_secret_redaction

DATA = Path(os.environ.get("HOURLIVE_DATA_DIR", "trades/hourlive"))
ENABLED = os.environ.get("HOURLIVE_ENABLED") == "1"
SIZE_SOL = float(os.environ.get("HOURLIVE_SIZE_SOL", "0.25"))
MAX_LOSS_SOL = float(os.environ.get("HOURLIVE_MAX_LOSS_SOL", "0.5"))
ROUND_S = 3600
TOP_N = 3
TAKE_PROFIT = 0.60
STOP_LOSS = 0.20
WATCH_EVERY = 20
TREND_KEYS = ("trend5m", "trend1h", "trend6h")
# A buy that failed before any transaction was sent is retried this long into the round.
RETRY_S = 300
# A position with no Jupiter sell route on this many checks in a row (~20 s apart)
# was rugged: it moves to stranded and a new round starts at once.
RUG_NO_ROUTE_CHECKS = 12
# Never sell for less than this share of cost: a quote that low means the pool was
# drained (Grok AI: 0.35 SOL sold for 0.00006 a minute after buying). Selling locks
# in ~100% loss; holding as stranded and retrying each round costs nothing more.
SELL_FLOOR = 0.40
# How long an unconfirmed buy is re-checked before it is written off as dropped.
LIMBO_S = 900
# Set to the rugged coin's mint to lift the pause that rug set.
RESUME_AFTER_RUG = os.environ.get("HOURLIVE_RESUME_AFTER_RUG", "").strip()
# verify_token thresholds; see the module docstring.
MIN_TOKEN_AGE_H = 24.0
MIN_ORGANIC_SCORE = 50.0
MAX_TOP_HOLDERS_PCT = 50.0
# Token-2022 extensions that let the issuer take, block or tax our tokens.
BAD_EXTENSIONS = {"permanentDelegate", "transferHook", "transferFeeConfig", "nonTransferable",
                  "pausableConfig"}
# Candidates looked up per round at most, so a list full of rejects cannot stall it.
MAX_VERIFY = 15
# A scan whose trending lists all failed is retried this many times, this far apart, per round.
FEED_RETRIES = 2
FEED_RETRY_S = 300
JUP_TOKENS = "https://lite-api.jup.ag/tokens/v2/search"
# Seconds before each Jupiter token read; only a 429 goes past the first JUP_WAITS.
JUP_429_WAITS = (0, 2, 5, 10, 20, 30)
JUP_WAITS = 4

# farmlive.buy() gates real sends on its module flag; this process has its own.
fl.ENABLED = ENABLED

logger = logging.getLogger("hourlive")


class HourChain(fl.Chain):
    def send(self, tx_b64: str) -> str | None:
        """farmlive's send, but a rejection logs the simulation's last program logs."""
        doc = self.call("sendTransaction", [tx_b64, {"encoding": "base64", "skipPreflight": False,
                                                     "preflightCommitment": "confirmed", "maxRetries": 3}])
        if doc and "result" in doc:
            return doc["result"]
        err = (doc or {}).get("error") or {}
        data = err.get("data") or {}
        tail = [ln[:160] for ln in (data.get("logs") or [])[-8:]]
        logger.warning(f"[send] rejected: {err.get('message') or str(doc)[:200]} "
                       f"err {data.get('err')} logs tail {tail}")
        return None


def token_reasons(tok: dict | None, extensions: list[str], now: float) -> list[str]:
    """Why a mint fails verification; empty means it passes.

    tok is the mint's Jupiter tokens/v2 record (None when Jupiter has none or the
    lookup failed); extensions are its Token-2022 extension names.
    """
    if not tok:
        return ["no Jupiter token record"]
    out = []
    audit = tok.get("audit") or {}
    verified = bool(tok.get("isVerified"))
    if audit.get("isSus"):
        out.append("Jupiter flags it suspicious")
    if not audit.get("freezeAuthorityDisabled"):
        out.append("freeze authority enabled")
    if not audit.get("mintAuthorityDisabled") and not verified:
        out.append("mint authority enabled")
    try:
        created = calendar.timegm(time.strptime(tok["createdAt"][:19], "%Y-%m-%dT%H:%M:%S"))
        age_h = (now - created) / 3600
    except (KeyError, TypeError, ValueError):
        age_h = None
    if age_h is None or age_h < MIN_TOKEN_AGE_H:
        out.append(f"token age {'unknown' if age_h is None else f'{age_h:.1f} h'} < {MIN_TOKEN_AGE_H:.0f} h")
    organic = tok.get("organicScore")
    if not isinstance(organic, (int, float)) or organic < MIN_ORGANIC_SCORE:
        out.append(f"organic score {organic} < {MIN_ORGANIC_SCORE:.0f}")
    top = audit.get("topHoldersPercentage")
    if isinstance(top, (int, float)) and top > MAX_TOP_HOLDERS_PCT:
        out.append(f"top holders {top:.0f}% > {MAX_TOP_HOLDERS_PCT:.0f}%")
    bad = sorted(BAD_EXTENSIONS & set(extensions))
    if bad:
        out.append(f"Token-2022 extensions {bad}")
    return out


def pick(snap: dict[str, dict], ok=lambda r: True) -> tuple[dict | None, list[dict]]:  # noqa: ANN001
    """(coin to buy or None, the top-3 by 24 h volume) from a discover() snapshot.

    ok(record) decides whether a coin may rank; at most MAX_VERIFY are asked.
    """
    trending = [r for r in snap.values() if any(k in r.get("ranks", {}) for k in TREND_KEYS)]
    top: list[dict] = []
    for r in sorted(trending, key=lambda r: -r["vol"]["h24"])[:MAX_VERIFY]:
        if ok(r):
            top.append(r)
            if len(top) == TOP_N:
                break
    up = [r for r in top if r["pc"].get("h1", 0.0) > 0]
    return (max(up, key=lambda r: r["pc"]["h1"]) if up else None), top


class HourLive(fl.FarmLive):
    def __init__(self, kp) -> None:  # noqa: ANN001
        super().__init__(kp)
        self.round_start = 0.0
        self.baseline_sol: float | None = None
        self.halted = False
        self.pending: dict | None = None
        self.jup_error: int | str | None = None
        self.picked_at = 0.0  # when the round's pick was made; the retry window runs from here
        self.last_q: dict | None = None
        self.sent = False
        self.stranded: dict[str, dict] = {}
        # Mints that ever rugged (lost every sell route); never bought again, even once sold.
        self.rugged: set[str] = set()
        self.exclude: set[str] = set()
        self.selling = False
        self.limbo: dict | None = None
        self.paper_pnl = 0.0
        # Set by a rug; no buys until Rock lifts it (see RESUME_AFTER_RUG).
        self.rug_pause: dict | None = None
        # mint -> the Jupiter record and extensions verify_token judged, kept for the buy's record.
        self.seen: dict[str, dict] = {}
        self.round_top: list[dict] = []
        self.feed_retries = 0
        self.chain = HourChain()

    def jup_token(self, mint: str) -> dict | None:
        """The mint's Jupiter tokens/v2 record, or None if Jupiter has none or cannot be read.

        A failed read (429, 5xx, timeout) is retried and, if it never succeeds, left
        in self.jup_error so the rejection says "unreadable" rather than "no record".
        A 429 keeps backing off past a full minute (JUP_429_WAITS), since the lite
        API's limit is per minute and shared with the other testers.
        """
        self.jup_error = None
        for i, wait in enumerate(JUP_429_WAITS):
            if i >= JUP_WAITS and self.jup_error != 429:
                break
            time.sleep(wait)
            doc = fl.http(f"{JUP_TOKENS}?query={mint}")
            if isinstance(doc, list):
                self.jup_error = None
                return next((t for t in doc if t.get("id") == mint), None)
            err = doc if isinstance(doc, dict) else {}
            self.jup_error = err.get("_http") or err.get("_error") or "bad response"
        return None

    def extensions(self, mint: str) -> list[str] | None:
        """The mint's Token-2022 extension names ([] for SPL Token); None if unreadable.

        A failed RPC read (no "result") is retried like jup_token, so a transient
        error does not reject a coin as "mint account unreadable".
        """
        doc = None
        for wait in (0, 2, 5, 10):
            time.sleep(wait)
            doc = self.chain.call("getAccountInfo", [mint, {"encoding": "jsonParsed"}])
            if doc and "result" in doc:
                break
        try:
            info = doc["result"]["value"]["data"]["parsed"]["info"]
        except (KeyError, TypeError):
            return None
        return [e.get("extension") for e in info.get("extensions") or []]

    def verify_token(self, r: dict) -> bool:
        """True when r's mint passes token_reasons; logs why when it does not."""
        exts = self.extensions(r["mint"])
        tok = self.jup_token(r["mint"])
        self.seen[r["mint"]] = {"jup": tok, "extensions": exts}
        reasons = token_reasons(tok, exts or [], time.time())
        if tok is None and self.jup_error is not None:
            reasons = [f"Jupiter record unreadable ({self.jup_error})"]
        if exts is None:
            reasons.append("mint account unreadable")
        if reasons:
            logger.warning(f"[verify] {r['symbol']} {r['mint']} rejected: {'; '.join(reasons)}")
        return not reasons

    def quote(self, inp: str, out: str, amount: int, slippage: int) -> dict | None:
        if not self.exclude:
            self.last_q = super().quote(inp, out, amount, slippage)
            return self.last_q
        skip = urllib.parse.quote(",".join(sorted(self.exclude)))
        doc = fl.jup(f"{fl.JUP_SWAP}/quote?inputMint={inp}&outputMint={out}&amount={amount}"
                     f"&slippageBps={slippage}&restrictIntermediateTokens=true&excludeDexes={skip}")
        self.rate_limited = bool(doc and doc.get("_http") == 429)
        if not doc or "outAmount" not in doc:
            logger.warning(f"[quote] {inp[:6]}->{out[:6]} without {sorted(self.exclude)} failed: "
                           f"{str(doc)[:200]}")
            doc = None
        self.last_q = doc
        return doc

    def swap(self, q: dict) -> tuple[str | None, str]:
        self.sent = True
        sig, status = super().swap(q)
        self.last_swap = (sig, status)
        if self.selling and status == "SUBMIT_FAILED":
            labels = {(r.get("swapInfo") or {}).get("label") for r in q.get("routePlan") or []}
            labels.discard(None)
            if labels - self.exclude:
                self.exclude |= labels
                logger.warning(f"[sell] route rejected; next quote excludes {sorted(self.exclude)}")
        return sig, status

    def buy(self, r: dict, size_sol: float, note: str = "") -> dict | None:
        """farmlive's buy when live; on paper, the same quote and fill checks, filled at the quote."""
        if ENABLED:
            return super().buy(r, size_sol, note)
        mint, sym = r["mint"], r["symbol"]
        lamports = int(size_sol * 1e9)
        q = self.quote(fl.SOL_MINT, mint, lamports, fl.BUY_SLIPPAGE_BPS)
        if not q:
            logger.warning(f"[buy] {sym} no quote")
            return None
        tokens = int(q["outAmount"])
        cost = self.fill_cost(r.get("pool"), mint, lamports, tokens)
        if cost is None or cost > fl.MAX_FILL_COST:
            shown = "unknown" if cost is None else f"{cost:.1%}"
            logger.warning(f"[buy] {sym} skipped: fill cost vs pool price {shown}")
            return None
        self.sent = True
        self.log_trade({"action": "buy", "symbol": sym, "mint": mint, "sol": size_sol, "tokens": tokens,
                        "status": "PAPER", "note": note})
        logger.warning(f"[paper] buy {sym} {mint} {size_sol} SOL -> {tokens} units ({note})")
        return {"mint": mint, "symbol": sym, "pool": r.get("pool"), "tokens": tokens,
                "cost_sol": size_sol, "t0": time.time(), "age0_h": r.get("age_h"), "liq0": r.get("liq"),
                "peak_sol": size_sol, "last_sol": size_sol, "fails": 0}

    @staticmethod
    def token_view(tok: dict | None, now: float) -> dict:
        """The Jupiter fields a rug analysis compares, from a tokens/v2 record."""
        tok = tok or {}
        audit = tok.get("audit") or {}
        try:
            age_h = round((now - calendar.timegm(time.strptime(tok["createdAt"][:19],
                                                               "%Y-%m-%dT%H:%M:%S"))) / 3600, 1)
        except (KeyError, TypeError, ValueError):
            age_h = None
        st = tok.get("stats1h") or {}
        return {"age_h": age_h, "verified": tok.get("isVerified"), "organic": tok.get("organicScore"),
                "sus": audit.get("isSus"), "top_pct": audit.get("topHoldersPercentage"),
                "dev_pct": audit.get("devBalancePercentage"), "dev_mints": audit.get("devMints"),
                "holders": tok.get("holderCount"), "liq_usd": tok.get("liquidity"), "mcap": tok.get("mcap"),
                "launchpad": tok.get("launchpad"), "h1_change": st.get("priceChange"),
                "h1_liq_change": st.get("liquidityChange"), "h1_organic_buyers": st.get("numOrganicBuyers")}

    def record_buy(self, choice: dict, pos: dict) -> None:
        """Keep what the buy was decided on: in the position, and in decisions.jsonl."""
        seen = self.seen.get(choice["mint"]) or {}
        now = time.time()
        rec = {"time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
               "symbol": choice["symbol"], "mint": choice["mint"], "pool": choice.get("pool"),
               "dex": choice.get("dex"), "pool_age_h": round(choice.get("age_h") or 0, 1),
               "pool_liq_usd": choice.get("liq"), "vol24_usd": choice["vol"]["h24"],
               "h1": choice["pc"].get("h1"), "ranks": choice.get("ranks"),
               "top": [r["symbol"] for r in self.round_top],
               "jup": self.token_view(seen.get("jup"), now), "extensions": seen.get("extensions")}
        pos["decision"] = rec
        with (DATA / "decisions.jsonl").open("a") as f:
            f.write(json.dumps(rec) + "\n")
        logger.warning(f"[decision] {rec['symbol']}: {json.dumps(rec)[:600]}")

    def pause_for_rug(self, pos: dict, how: str) -> None:
        """Stop all buying after a rug and log the buy-time view beside the current one."""
        mint = pos["mint"]
        self.rugged.add(mint)
        if self.rug_pause:
            return
        now = time.time()
        pair = self.pool_pair(pos.get("pool")) or {}
        after = {"jup": self.token_view(self.jup_token(mint), now),
                 "pool_liq_usd": (pair.get("liquidity") or {}).get("usd"),
                 "pool_h1_change": (pair.get("priceChange") or {}).get("h1"),
                 "held_min": round((now - pos.get("t0", now)) / 60, 1)}
        self.rug_pause = {"mint": mint, "symbol": pos["symbol"], "how": how,
                          "time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)),
                          "cost_sol": pos["cost_sol"], "before": pos.get("decision"), "after": after}
        with (DATA / "rugs.jsonl").open("a") as f:
            f.write(json.dumps(self.rug_pause) + "\n")
        logger.warning(f"[rug-pause] {pos['symbol']} {mint} rugged ({how}); buying PAUSED until Rock "
                       f"sets HOURLIVE_RESUME_AFTER_RUG={mint}")
        logger.warning(f"[rug-pause] at buy: {json.dumps(pos.get('decision'))[:620]}")
        logger.warning(f"[rug-pause] now: {json.dumps(after)[:620]}")
        self.save()

    def sell(self, pos: dict, why: str) -> bool:
        ex = self.exec_value(pos)
        if ex is not None and ex < SELL_FLOOR * pos["cost_sol"]:
            logger.warning(f"[sell] {pos['symbol']} refused: quote {ex:.5f} SOL is under "
                           f"{SELL_FLOOR:.0%} of cost {pos['cost_sol']}; pool looks drained, holding")
            self.pause_for_rug(pos, f"sell quote {ex:.5f} SOL under {SELL_FLOOR:.0%} of cost")
            return False
        if not ENABLED:
            if ex is None:
                logger.warning(f"[paper] sell {pos['symbol']} {why}: no sell route")
                return False
            pnl = ex - pos["cost_sol"]
            self.paper_pnl += pnl
            self.log_trade({"action": "sell", "symbol": pos["symbol"], "mint": pos["mint"],
                            "sol": round(ex, 6), "tokens": pos["tokens"], "status": "PAPER",
                            "note": f"{why}; pnl {pnl:+.4f} SOL"})
            logger.warning(f"[paper] sell {pos['symbol']} {why}: got {ex:.4f} SOL (cost {pos['cost_sol']}) "
                           f"pnl {pnl:+.4f}; paper total {self.paper_pnl:+.4f} SOL")
            return True
        self.selling, self.exclude = True, set()
        try:
            return super().sell(pos, why)
        finally:
            self.selling, self.exclude = False, set()

    def sol_pair(self, pool: str | None, mint: str) -> bool:
        """True when DexScreener lists pool as mint/SOL, so priceNative is SOL per token."""
        pair = self.pool_pair(pool) or {}
        return ((pair.get("baseToken") or {}).get("address") == mint
                and (pair.get("quoteToken") or {}).get("address") == fl.SOL_MINT)

    def fill_cost(self, pool: str | None, mint: str, lamports: int, out_raw: int) -> float | None:
        """Fill cost of the buy; 1.0 (skip) when Jupiter's route avoids the chosen pool."""
        amms = {(leg.get("swapInfo") or {}).get("ammKey") for leg in (self.last_q or {}).get("routePlan") or []}
        if pool and amms and pool not in amms:
            logger.warning(f"[buy] route avoids the trending pool {pool[:8]} (via {sorted(a[:8] for a in amms if a)}); "
                           "skipping, a side pool can be drained right after we buy")
            return 1.0
        return self._fill_cost(pool, mint, lamports, out_raw)

    def _fill_cost(self, pool: str | None, mint: str, lamports: int, out_raw: int) -> float | None:
        """Pool-price fill cost on a SOL pool, else Jupiter's own price impact.

        On a USDC- or USD1-quoted pool DexScreener's priceNative is not in SOL, so
        the pool check read FIGHT's fill as a 100% loss and skipped the round.
        """
        cost = super().fill_cost(pool, mint, lamports, out_raw) if self.sol_pair(pool, mint) else None
        if cost is None and self.last_q:
            try:
                cost = float(self.last_q["priceImpactPct"])
                logger.warning(f"[buy] no SOL pool price; using Jupiter price impact {cost:.2%}")
            except (KeyError, TypeError, ValueError):
                return None
        return cost

    def value_sol(self, pos: dict) -> float | None:
        """What selling the whole position returns now per Jupiter, in SOL; None if unknown.

        farmlive's DexScreener valuation assumes a SOL-quoted pool; top-volume
        coins often trade against USDC, where it would read many times too high.
        """
        return self.exec_value(pos)

    def try_buy(self, choice: dict) -> None:
        """Buy choice; keep it pending for a retry when nothing reached the chain."""
        self.sent, self.last_swap = False, (None, "")
        before = self.chain.token_balance(self.owner, choice["mint"]) if ENABLED else 0
        pos = self.buy(choice, SIZE_SOL, note=f"round h1 {choice['pc']['h1']:+.1%}")
        self.pending = None
        sig, status = self.last_swap
        if pos:
            self.positions[choice["mint"]] = pos
            self.record_buy(choice, pos)
        elif not self.sent or (sig is None and status in ("NO_TX", "SUBMIT_FAILED")):
            # Nothing reached the chain (e.g. Jupiter's swap API answered 429), so a retry
            # cannot double-buy.
            self.pending = choice
        elif sig and status == "UNCONFIRMED":
            self.limbo = {"mint": choice["mint"], "symbol": choice["symbol"], "pool": choice.get("pool"),
                          "sig": sig, "before": before or 0, "sol": SIZE_SOL, "t": time.time(),
                          "age0_h": choice.get("age_h"), "liq0": choice.get("liq")}
            logger.warning(f"[limbo] {choice['symbol']} buy unconfirmed; re-checking it for "
                           f"{LIMBO_S // 60} min and adopting the tokens if they land")
        self.save()

    def check_limbo(self, now: float) -> None:
        """Adopt an unconfirmed buy's tokens once they show up; drop it if it reverted or expired."""
        lb = self.limbo
        if not lb:
            return
        held = self.chain.token_balance(self.owner, lb["mint"])
        got = None if held is None else held - lb["before"]
        if got is not None and got > 0:
            self.limbo = None
            pos = {"mint": lb["mint"], "symbol": lb["symbol"], "pool": lb.get("pool"), "tokens": got,
                   "cost_sol": lb["sol"], "t0": lb["t"], "age0_h": lb.get("age0_h"),
                   "liq0": lb.get("liq0"), "peak_sol": lb["sol"], "last_sol": lb["sol"], "fails": 0}
            self.positions[lb["mint"]] = pos
            self.log_trade({"action": "adopted", "symbol": lb["symbol"], "mint": lb["mint"],
                            "sol": lb["sol"], "tokens": got, "sig": lb["sig"], "status": "LANDED",
                            "note": "unconfirmed buy landed late; now the round's position"})
            logger.warning(f"[limbo] {lb['symbol']} buy landed late: {got} units adopted as the position")
            self.save()
            return
        status = self.chain.status(lb["sig"])
        if status == "REVERTED" or (got == 0 and now - lb["t"] >= LIMBO_S):
            logger.warning(f"[limbo] {lb['symbol']} buy {status.lower()}, no tokens arrived; dropped")
            self.log_trade({"action": "dropped", "symbol": lb["symbol"], "mint": lb["mint"],
                            "sig": lb["sig"], "status": status, "note": "unconfirmed buy never landed"})
            self.limbo = None
            self.save()

    def load(self) -> None:
        p = DATA / "state.json"
        if p.exists():
            st = json.loads(p.read_text())
            self.positions = st.get("positions", {})
            self.round_start = st.get("round_start", 0.0)
            self.baseline_sol = st.get("baseline_sol")
            self.halted = st.get("halted", False)
            self.stranded = st.get("stranded", {})
            self.rugged = set(st.get("rugged", []))
            self.limbo = st.get("limbo")
            self.paper_pnl = st.get("paper_pnl", 0.0)
            self.rug_pause = st.get("rug_pause")
        if self.rug_pause and RESUME_AFTER_RUG and RESUME_AFTER_RUG == self.rug_pause["mint"]:
            logger.warning(f"[rug-pause] lifted by Rock after {self.rug_pause['symbol']}; buying resumes")
            self.rug_pause = None
        self.seed_stranded()
        self.seed_limbo()
        self.seed_rugged()

    def seed_rugged(self) -> None:
        """Rebuild the never-rebuy set from the ledger's "rugged" rows."""
        path = DATA / "trades.csv"
        if path.exists():
            with path.open() as f:
                self.rugged |= {r["mint"] for r in csv.DictReader(f) if r.get("action") == "rugged"}

    def seed_limbo(self) -> None:
        """Re-check the latest buy if an older build logged it UNCONFIRMED and nothing followed."""
        path = DATA / "trades.csv"
        if self.limbo or not path.exists():
            return
        with path.open() as f:
            rows = list(csv.DictReader(f))
        if not rows:
            return
        b = rows[-1]
        if (b.get("action") != "buy" or b.get("status") != "UNCONFIRMED" or not b.get("sig")
                or b["mint"] in self.positions or b["mint"] in self.stranded):
            return
        try:
            t = calendar.timegm(time.strptime(b["time_utc"], "%Y-%m-%dT%H:%M:%SZ"))
            sol = float(b["sol"])
        except (KeyError, ValueError):
            return
        # The buy logged its token delta as 0, so any balance now came from it.
        self.limbo = {"mint": b["mint"], "symbol": b["symbol"], "pool": None, "sig": b["sig"],
                      "before": 0, "sol": sol, "t": t, "age0_h": None, "liq0": None}
        logger.warning(f"[limbo] re-checking {b['symbol']}'s unconfirmed buy {b['sig'][:12]}")

    def seed_stranded(self) -> None:
        """Re-adopt coins an older build gave up on ("recorded as lost") as stranded."""
        path = DATA / "trades.csv"
        if not path.exists():
            return
        buys: dict[str, dict] = {}
        last: dict[str, dict] = {}
        with path.open() as f:
            for row in csv.DictReader(f):
                last[row["mint"]] = row
                if row.get("action") == "buy" and row.get("status") == "SUCCESS":
                    buys[row["mint"]] = row
        for mint, row in last.items():
            if (row.get("action") == "closed" and mint in buys and mint not in self.stranded
                    and mint not in self.positions):
                b = buys[mint]
                self.stranded[mint] = {"mint": mint, "symbol": b["symbol"], "tokens": int(b["tokens"]),
                                       "cost_sol": float(b["sol"]), "t0": 0.0}
                logger.warning(f"[stranded] re-adopted {b['symbol']} {mint}; selling it next round")

    def own_pnl(self) -> float:
        """This strategy's SOL P&L from its ledger, open position at cost; stranded coins lost."""
        pnl = 0.0
        path = DATA / "trades.csv"
        if path.exists():
            with path.open() as f:
                for r in csv.DictReader(f):
                    try:
                        sol = float(r.get("sol") or 0)
                    except ValueError:
                        continue
                    if r.get("action") == "buy" and r.get("status") == "SUCCESS":
                        pnl -= sol
                    elif r.get("action") == "adopted":
                        pnl -= sol
                    elif r.get("action") == "sell" and r.get("status") != "PAPER":
                        pnl += sol
        return pnl + sum(p["cost_sol"] for p in self.positions.values())

    def save(self) -> None:
        st = {"positions": self.positions, "round_start": self.round_start,
              "baseline_sol": self.baseline_sol, "halted": self.halted,
              "stranded": self.stranded, "rugged": sorted(self.rugged), "limbo": getattr(self, "limbo", None),
              "paper_pnl": self.paper_pnl, "rug_pause": self.rug_pause}
        tmp = DATA / "state.json.tmp"
        tmp.write_text(json.dumps(st, indent=1))
        tmp.replace(DATA / "state.json")

    def log_trade(self, row: dict) -> None:
        path = DATA / "trades.csv"
        new = not path.exists()
        fields = ["time_utc", "action", "symbol", "mint", "sol", "tokens", "sig", "status", "note"]
        with path.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", restval="")
            if new:
                w.writeheader()
            w.writerow({"time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())} | row)

    def exec_value(self, pos: dict) -> float | None:
        """What selling the whole position returns now per Jupiter, in SOL; None if no route."""
        q = self.quote(pos["mint"], fl.SOL_MINT, pos["tokens"], fl.SELL_SLIPPAGE_BPS)
        return int(q["outAmount"]) / 1e9 if q else None

    def close(self, mint: str, pos: dict, why: str) -> None:
        if self.sell(pos, why):
            self.positions.pop(mint)
        else:
            pos["sell_fails"] = pos.get("sell_fails", 0) + 1
            if pos["sell_fails"] >= 5:
                logger.warning(f"[close] {pos['symbol']} unsellable after 5 tries; "
                               "kept as stranded, retried each round")
                self.log_trade({"action": "closed", "symbol": pos["symbol"], "mint": mint,
                                "note": "no sell route; stranded, retried each round"})
                self.stranded[mint] = self.positions.pop(mint)
        self.save()

    def retry_stranded(self) -> None:
        for mint, pos in list(self.stranded.items()):
            if self.sell(pos, "stranded retry"):
                self.stranded.pop(mint)
                self.log_trade({"action": "recovered", "symbol": pos["symbol"], "mint": mint,
                                "note": "stranded coin sold"})
                logger.warning(f"[stranded] {pos['symbol']} sold")
            self.save()

    def watch(self, now: float) -> None:
        for mint, pos in list(self.positions.items()):
            if now - pos["t0"] >= ROUND_S or now - self.round_start >= ROUND_S:
                self.close(mint, pos, "round end")
                continue
            v = self.value_sol(pos)
            if v is None:
                pos["no_route"] = pos.get("no_route", 0) + 1
                if pos["no_route"] >= RUG_NO_ROUTE_CHECKS:
                    logger.warning(f"[rug] {pos['symbol']} has had no sell route for "
                                   f"{pos['no_route']} checks; moved to stranded, starting a new round")
                    self.log_trade({"action": "rugged", "symbol": pos["symbol"], "mint": mint,
                                    "note": "no sell route; stranded, retried each round"})
                    self.stranded[mint] = self.positions.pop(mint)
                    self.pause_for_rug(pos, f"no sell route for {pos['no_route']} checks")
                    self.round_start = 0.0
                self.save()
                continue
            pos["no_route"] = 0
            pos["last_sol"] = v
            ret = v / pos["cost_sol"] - 1
            if ret >= TAKE_PROFIT or ret <= -STOP_LOSS:
                ex = self.exec_value(pos)
                ex_ret = None if ex is None else ex / pos["cost_sol"] - 1
                if ret >= TAKE_PROFIT and ex_ret is not None and ex_ret >= TAKE_PROFIT:
                    self.close(mint, pos, f"take profit {ex_ret:+.1%}")
                elif ret <= -STOP_LOSS and (ex_ret is None or ex_ret <= -STOP_LOSS):
                    shown = "no route" if ex_ret is None else f"{ex_ret:+.1%}"
                    self.close(mint, pos, f"stop loss {shown}")
                else:
                    shown = "none" if ex_ret is None else f"{ex_ret:+.1%}"
                    logger.warning(f"[watch] {pos['symbol']} price says {ret:+.1%} but Jupiter "
                                   f"quote says {shown}; ignoring tick")
            self.save()

    def new_round(self, now: float) -> None:
        self.round_start = now
        self.save()
        if self.stranded:
            self.retry_stranded()
        bal = None
        for _ in range(5):
            bal = self.chain.sol_balance(self.owner) if self.owner else None
            if bal is not None or not self.owner:
                break
            time.sleep(3)
        if bal is None and ENABLED:
            # One failed balance read must not cost the whole hour: retry the round in a minute.
            logger.warning("[round] wallet balance unreadable; retrying the round in 1 min")
            self.round_start = now - ROUND_S + 60
            self.save()
            return
        if bal is not None and self.baseline_sol is None:
            self.baseline_sol = bal / 1e9
            self.save()
        if self.halted:
            logger.warning("[round] halted by the loss limit; not buying")
            return
        if self.rug_pause:
            logger.warning(f"[round] paused since {self.rug_pause['symbol']} rugged at "
                           f"{self.rug_pause['time_utc']}; not buying until Rock lifts it")
            return
        if not ENABLED and self.paper_pnl <= -MAX_LOSS_SOL:
            logger.warning(f"[paper] total {self.paper_pnl:+.4f} SOL is past the {MAX_LOSS_SOL} SOL loss "
                           "limit; live would have halted, paper keeps trading")
        own = self.own_pnl() if ENABLED else 0.0
        if ENABLED and own <= -MAX_LOSS_SOL:
            self.halted = True
            self.save()
            logger.warning(f"[halt] hourly P&L {own:+.4f} SOL reached the -{MAX_LOSS_SOL} limit; "
                           "no more buys")
            return
        snap = feeds.discover()
        if not any(any(k in r.get("ranks", {}) for k in TREND_KEYS) for r in (snap or {}).values()):
            # Every trending list failed (GeckoTerminal 429s, shared with the other testers):
            # an empty top 3 is a feed outage, not a market with nothing to buy.
            if self.feed_retries < FEED_RETRIES:
                self.feed_retries += 1
                logger.warning(f"[round] trending lists unreadable; retrying the scan in "
                               f"{FEED_RETRY_S // 60} min ({self.feed_retries}/{FEED_RETRIES})")
                self.round_start = now - ROUND_S + FEED_RETRY_S
                self.save()
            else:
                logger.warning("[round] trending lists still unreadable; skipping round")
                self.feed_retries = 0
            return
        self.feed_retries = 0
        self.seen = {}
        choice, top = pick(snap, self.verify_token)
        self.round_top = top
        shown = ", ".join(f"{r['symbol']} vol ${r['vol']['h24'] / 1e6:.1f}M h1 {r['pc']['h1']:+.1%}"
                          for r in top)
        logger.warning(f"[round] top {TOP_N}: {shown}")
        if not choice:
            logger.warning(f"[round] none of the {len(top)} verified coins is up over 1 h; skipping")
            return
        if self.limbo:
            logger.warning(f"[round] {self.limbo['symbol']}'s buy is still unconfirmed; not buying")
            return
        if choice["mint"] in self.rugged:
            logger.warning(f"[round] {choice['symbol']} rugged on us before; skipping")
            return
        if choice["mint"] in self.stranded:
            logger.warning(f"[round] {choice['symbol']} is stranded (no sell route); skipping")
            return
        if ENABLED and (bal is None or bal / 1e9 < SIZE_SOL + fl.RESERVE_SOL):
            logger.warning(f"[round] balance {bal} lamports too low for {SIZE_SOL} SOL; skipping")
            return
        self.picked_at = time.time()
        self.try_buy(choice)

    def run(self) -> None:
        bal = self.chain.sol_balance(self.owner) if self.owner else None
        shown = "unknown" if bal is None else f"{bal / 1e9:.4f}"
        logger.warning(f"hourlive {'LIVE' if ENABLED else 'PAPER'} paper total {self.paper_pnl:+.4f} wallet {self.owner} "
                       f"balance {shown} SOL size {SIZE_SOL} max loss {MAX_LOSS_SOL} "
                       f"own P&L {self.own_pnl():+.4f} open {len(self.positions)} halted {self.halted} "
                       f"stranded {[p['symbol'] for p in self.stranded.values()]} "
                       f"limbo {self.limbo['symbol'] if self.limbo else None} "
                       f"rug pause {self.rug_pause['symbol'] if self.rug_pause else None}")
        if ENABLED:
            self.check_limbo(time.time())
        if not self.positions:
            self.round_start = 0.0  # nothing open: start a round now rather than wait out the old one
        last_status = 0.0
        while True:
            now = time.time()
            try:
                if ENABLED:
                    self.check_limbo(now)
                self.watch(now)
                if now - self.round_start >= ROUND_S:
                    for mint, pos in list(self.positions.items()):
                        self.close(mint, pos, "round end")
                    self.pending = None
                    self.new_round(now)
                elif self.pending and not self.positions and now - max(self.round_start, self.picked_at) < RETRY_S:
                    self.try_buy(self.pending)
                elif self.pending and now - max(self.round_start, self.picked_at) >= RETRY_S:
                    logger.warning(f"[round] gave up buying {self.pending['symbol']} this round")
                    self.pending = None
                if now - last_status >= 600:
                    last_status = now
                    logger.info(f"[status] open {len(self.positions)} halted {self.halted} "
                                f"{'rug-paused ' if self.rug_pause else ''}"
                                f"{'' if ENABLED else f'paper total {self.paper_pnl:+.4f} SOL '}"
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
    # Paper never loads the key, so it cannot sign anything.
    kp = fl.load_keypair() if ENABLED and os.environ.get("SOLANA_PRIVATE_KEY") else None
    if ENABLED and kp is None:
        raise SystemExit("HOURLIVE_ENABLED=1 needs SOLANA_PRIVATE_KEY")
    eng = HourLive(kp)
    eng.load()
    asyncio.run(asyncio.to_thread(eng.run))


if __name__ == "__main__":
    main()
