"""Live copy trader: mirror one wallet's SOL swaps of any coin, on any venue.

Follows COPYLIVE_WALLET only. Each buy it makes is copied with SIZE_SOL of the same
coin through Jupiter, whatever venue the leader used, including repeat buys of a
coin we hold. A buy is skipped when the quote's price per token is more than
SLIPPAGE_BPS worse than the leader's own fill (the swap carries the same slippage
cap). Each sell it makes sells the same share of our position; a sell of
FULL_EXIT_SHARE or more of its holding sells all of ours.

Limits on new buys: at most MAX_COINS different coins open (a repeat buy of a coin
already held is allowed at the cap), at most MAX_EXPOSURE_SOL of cost in open
copies, and none for the rest of the UTC day once that day's realized copy P&L is
DAILY_LOSS_SOL or worse, and none of a coin Jupiter dates more than MAX_TOKEN_AGE_H
hours old. Sells always run. A position whose Jupiter sell quote is
at or below (1 - CRASH) of its remaining cost on two checks in a row is sold whole.
A full exit whose attempts all fail stays marked and is retried every EXIT_RETRY_S
until it lands; the unconfirmed attempts are kept so a late landing is booked.
A buy needs SIZE_SOL + RESERVE_SOL in the wallet, which it shares with the hourly
trader, so the hourly round keeps its stake.

Every fill is read back from its own transaction, not from wallet balance changes,
because the hourly trader (and Rock's hand trades) move SOL in the same wallet.
copies.csv logs each copy: mint, our price, the leader's price, the gap between the
two, delay in seconds (our block time minus theirs) and realized SOL P&L. closed.csv
gets one row per coin once fully sold. After a full exit the empty token account is
closed, which refunds its ~0.002 SOL rent.

The leader is polled every POLL_S seconds with getSignaturesForAddress. On a
restart, buys older than STALE_BUY_S are not copied; sells still are.

Env: COPYLIVE_DATA_DIR, COPYLIVE_ENABLED ("1" trades real funds; anything else
paper-trades at Jupiter's quote and never loads the key), COPYLIVE_WALLET,
SOLANA_PRIVATE_KEY, SOLANA_NODE_RPC_ENDPOINT, and for a paper tester
COPYLIVE_MAX_TOKEN_AGE_H, COPYLIVE_MAX_COINS, COPYLIVE_MAX_EXPOSURE_SOL and
COPYLIVE_DAILY_LOSS_SOL (see the constants). COPYLIVE_RESET_DAY ("YYYY-MM-DD")
zeroes that UTC day's loss count once, lifting its halt; state remembers the reset, so
a restart the same day does not zero it again.
"""

from __future__ import annotations

import base64
import calendar
import csv
import json
import logging
import logging.handlers
import os
import sys
import time
from pathlib import Path

from solders.hash import Hash
from solders.instruction import AccountMeta, Instruction
from solders.message import MessageV0
from solders.pubkey import Pubkey
from solders.transaction import VersionedTransaction

import farmlive.engine as fl
from utils.logger import install_secret_redaction

DATA = Path(os.environ.get("COPYLIVE_DATA_DIR", "trades/copylive"))
ENABLED = os.environ.get("COPYLIVE_ENABLED") == "1"
LEADER = os.environ.get(
    "COPYLIVE_WALLET", "Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q"
).strip()
SIZE_SOL = float(os.environ.get("COPYLIVE_SIZE_SOL", "0.25"))
SLIPPAGE_BPS = 1500
# The four limits below are env-overridable for the paper tester (copypaper); the
# live trader runs on these defaults.
MAX_COINS = int(os.environ.get("COPYLIVE_MAX_COINS", "10"))
MAX_EXPOSURE_SOL = float(os.environ.get("COPYLIVE_MAX_EXPOSURE_SOL", "4.0"))
DAILY_LOSS_SOL = float(os.environ.get("COPYLIVE_DAILY_LOSS_SOL", "1.5"))
# Coins older than this are not copied: the leader's old-coin buys lost money.
# 0 turns the limit off; the age is still looked up and logged with each buy.
MAX_TOKEN_AGE_H = float(os.environ.get("COPYLIVE_MAX_TOKEN_AGE_H", "12"))
JUP_TOKENS = "https://lite-api.jup.ag/tokens/v2/search"
RESET_DAY = os.environ.get("COPYLIVE_RESET_DAY", "").strip()
CRASH = 0.80
CRASH_CONFIRM = 2
FULL_EXIT_SHARE = 0.98
# Sell slippage per attempt; a copy exit that fails strands the position.
SELL_SLIPPAGE_BPS = (1500, 2500, 4000)
RESERVE_SOL = 0.30
POLL_S = 1.0
CRASH_CHECK_S = 60
EXIT_RETRY_S = 300
STALE_BUY_S = 120
# The paper test ignored leader swaps under this size; buys still are, sells of a held coin are not.
MIN_LEADER_SOL = 0.01
# A leader signature whose transaction cannot be read yet is retried this long.
TX_WAIT_S = 30
LIMBO_S = 900
PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMP_AMM = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
WSOL = fl.SOL_MINT
ATA_PROGRAM = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"
USD_MINTS = {
    "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
    "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB",
}

logger = logging.getLogger("copylive")


def keys_of(tx: dict) -> list[str]:
    """Account keys of a getTransaction (json encoding) result, lookup-table keys included."""
    msg = (tx.get("transaction") or {}).get("message") or {}
    ks = [
        k if isinstance(k, str) else k.get("pubkey")
        for k in msg.get("accountKeys") or []
    ]
    la = (tx.get("meta") or {}).get("loadedAddresses") or {}
    return ks + (la.get("writable") or []) + (la.get("readonly") or [])


def wallet_delta(tx: dict, wallet: str, with_fee: bool = False) -> dict | None:
    """The wallet's side of a transaction; None if it failed or the wallet is not in it.

    Returns sol (SOL change, WSOL folded in; the network fee left out unless
    with_fee), tokens {mint: ui change} (USD stables dropped), pre {mint: ui
    balance before}, raw {mint: raw-unit change} and decimals {mint: int}.
    """
    meta = tx.get("meta") or {}
    if meta.get("err") is not None:
        return None
    ks = keys_of(tx)
    if wallet not in ks:
        return None
    i = ks.index(wallet)
    sol = (meta["postBalances"][i] - meta["preBalances"][i]) / 1e9
    if i == 0 and not with_fee:
        sol += meta.get("fee", 0) / 1e9
    tok: dict[str, float] = {}
    raw: dict[str, int] = {}
    pre: dict[str, float] = {}
    dec: dict[str, int] = {}
    for side, sign in (("preTokenBalances", -1), ("postTokenBalances", 1)):
        for b in meta.get(side) or []:
            if b.get("owner") != wallet:
                continue
            m, amt = b["mint"], b["uiTokenAmount"]
            tok[m] = tok.get(m, 0.0) + sign * float(amt.get("uiAmountString") or 0)
            raw[m] = raw.get(m, 0) + sign * int(amt.get("amount") or 0)
            dec[m] = int(amt.get("decimals", 0))
            if sign < 0:
                pre[m] = pre.get(m, 0.0) + float(amt.get("uiAmountString") or 0)
    sol += tok.pop(WSOL, 0.0)
    raw.pop(WSOL, None)
    for m in USD_MINTS:
        tok.pop(m, None)
        raw.pop(m, None)
    tok = {m: d for m, d in tok.items() if abs(d) > 1e-12}
    return {"sol": sol, "tokens": tok, "pre": pre, "raw": raw, "decimals": dec}


def dex_of(tx: dict) -> str:
    ks = set(keys_of(tx))
    return "pumpfun" if PUMP in ks else "pumpswap" if PUMP_AMM in ks else "other"


def leader_trade(tx: dict, wallet: str) -> dict | None:
    """A single-coin SOL swap by wallet: side, mint, sol, tokens, share sold, price; else None."""
    d = wallet_delta(tx, wallet)
    if not d or len(d["tokens"]) != 1:
        return None
    mint, dtok = next(iter(d["tokens"].items()))
    sol = d["sol"]
    if dtok > 0 and sol < 0:
        side = "buy"
    elif dtok < 0 and sol > 0:
        side = "sell"
    else:
        return None
    pre = d["pre"].get(mint, 0.0)
    share = 1.0 if pre <= 0 else min(1.0, abs(dtok) / pre)
    return {
        "side": side,
        "mint": mint,
        "sol": abs(sol),
        "tokens": abs(dtok),
        "share": share,
        "price": abs(sol) / abs(dtok),
        "decimals": d["decimals"].get(mint),
        "dex": dex_of(tx),
        "ts": tx.get("blockTime"),
    }


# Mint -> creation time (epoch s); a mint's createdAt never changes.
_CREATED: dict[str, float] = {}
# Seconds before each lookup attempt. The Jupiter endpoint is keyless and shared
# with every other process on the machine, so a 429 in a burst is routine; the
# later waits only run when the earlier attempts failed.
AGE_LOOKUP_WAITS = (0, 1, 2, 3)


def token_age_h(mint: str, now: float) -> tuple[float | None, str | None]:
    """The mint's age in hours from its Jupiter tokens/v2 createdAt.

    Returns (age, None), or (None, None) when Jupiter has no record or no date (a
    coin minutes old may not be listed yet), or (None, reason) when the lookup
    failed; the caller skips the buy only in that last case.
    """
    if mint in _CREATED:
        return (now - _CREATED[mint]) / 3600, None
    doc = None
    for wait in AGE_LOOKUP_WAITS:
        time.sleep(wait)
        doc = fl.http(f"{JUP_TOKENS}?query={mint}", timeout=4)
        if isinstance(doc, list):
            break
    if not isinstance(doc, list):
        err = doc if isinstance(doc, dict) else {}
        return None, str(err.get("_http") or err.get("_error") or "bad response")
    tok = next((t for t in doc if t.get("id") == mint), None)
    try:
        created = calendar.timegm(
            time.strptime(tok["createdAt"][:19], "%Y-%m-%dT%H:%M:%S")
        )
    except (KeyError, TypeError, ValueError):
        return None, None
    _CREATED[mint] = created
    return (now - created) / 3600, None


def utc_day(ts: float) -> str:
    return time.strftime("%Y-%m-%d", time.gmtime(ts))


class CopyLive(fl.FarmLive):
    def __init__(self, kp) -> None:  # noqa: ANN001
        super().__init__(kp)
        self.cursor: str | None = None
        self.queue: list[
            dict
        ] = []  # leader signatures seen, oldest first, not yet handled
        self.positions: dict[str, dict] = {}
        self.limbo: dict[str, dict] = {}  # our sig -> unconfirmed buy
        self.day = utc_day(time.time())
        self.day_pnl = 0.0
        self.total_pnl = 0.0
        self.reset_done = ""
        self.restated: list[str] = []
        self.last_crash_check = 0.0
        self.last_exit_retry = 0.0

    # ----- state
    def load(self) -> None:
        p = DATA / "state.json"
        if p.exists():
            st = json.loads(p.read_text())
            self.cursor = st.get("cursor")
            self.positions = st.get("positions", {})
            self.limbo = st.get("limbo", {})
            self.day = st.get("day", self.day)
            self.day_pnl = st.get("day_pnl", 0.0)
            self.total_pnl = st.get("total_pnl", 0.0)
            self.reset_done = st.get("reset_done", "")
            self.restated = st.get("restated", [])
        for mint, p in self.positions.items():
            if "exit_pending" in p:
                continue
            # State from before exits were retried: a position the leader has sold
            # out of while none of ours sold is a full exit that gave up.
            lb, ls = p.get("leader_buy_tokens", 0), p.get("leader_sell_tokens", 0)
            stuck = lb > 0 and ls >= FULL_EXIT_SHARE * lb and not p.get("sold_ui")
            p["exit_pending"] = "leader sold all" if stuck else None
            if stuck:
                logger.warning(
                    f"[exit] {mint} leader sold out earlier; retrying our sell"
                )
        self.roll_day(time.time())
        if RESET_DAY and RESET_DAY == self.day and self.reset_done != RESET_DAY:
            logger.warning(
                f"[day] {self.day} loss count {self.day_pnl:+.4f} SOL reset to 0 "
                "(COPYLIVE_RESET_DAY); copy buys resume"
            )
            self.day_pnl, self.reset_done = 0.0, RESET_DAY
            self.save()

    def save(self) -> None:
        st = {
            "cursor": self.cursor,
            "positions": self.positions,
            "limbo": self.limbo,
            "day": self.day,
            "day_pnl": self.day_pnl,
            "total_pnl": self.total_pnl,
            "reset_done": self.reset_done,
            "restated": self.restated,
        }
        tmp = DATA / "state.json.tmp"
        tmp.write_text(json.dumps(st, indent=1))
        tmp.replace(DATA / "state.json")

    def log_copy(self, row: dict) -> None:
        self._csv(
            "copies.csv",
            [
                "time_utc",
                "action",
                "mint",
                "status",
                "sol",
                "tokens",
                "our_price",
                "leader_price",
                "vs_leader",
                "delay_s",
                "pnl_sol",
                "day_pnl_sol",
                "our_sig",
                "leader_sig",
                "note",
            ],
            row,
        )

    def log_closed(self, row: dict) -> None:
        self._csv(
            "closed.csv",
            [
                "time_utc",
                "mint",
                "opened_utc",
                "buys",
                "bought_sol",
                "sold_sol",
                "avg_buy_price",
                "avg_sell_price",
                "leader_avg_buy",
                "leader_avg_sell",
                "avg_delay_s",
                "profit_sol",
                "why",
            ],
            row,
        )

    def _csv(self, name: str, fields: list[str], row: dict) -> None:
        path = DATA / name
        new = not path.exists()
        with path.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore", restval="")
            if new:
                w.writeheader()
            w.writerow(
                {"time_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())} | row
            )

    # ----- limits
    def roll_day(self, now: float) -> None:
        if utc_day(now) != self.day:
            if self.day_pnl <= -DAILY_LOSS_SOL:
                logger.warning(f"[day] new UTC day; the {self.day} loss halt is lifted")
            self.day, self.day_pnl = utc_day(now), 0.0
            self.save()

    def exposure(self) -> float:
        return sum(p["cost_sol"] for p in self.positions.values()) + sum(
            b["sol"] for b in self.limbo.values()
        )

    def buy_block(self, mint: str) -> str | None:
        """Why a copy buy of mint may not go ahead now; None when it may."""
        if self.day_pnl <= -DAILY_LOSS_SOL:
            return f"day's copy P&L {self.day_pnl:+.4f} SOL hit the -{DAILY_LOSS_SOL} limit"
        held = set(self.positions) | {b["mint"] for b in self.limbo.values()}
        if mint not in held and len(held) >= MAX_COINS:
            return f"{len(held)} coins open (max {MAX_COINS})"
        if self.exposure() + SIZE_SOL > MAX_EXPOSURE_SOL + 1e-9:
            return f"open copies {self.exposure():.2f} SOL + {SIZE_SOL} would pass {MAX_EXPOSURE_SOL}"
        return None

    def book(self, pnl: float) -> None:
        self.roll_day(time.time())
        self.day_pnl += pnl
        self.total_pnl += pnl
        if self.day_pnl <= -DAILY_LOSS_SOL:
            logger.warning(
                f"[halt] copy P&L today {self.day_pnl:+.4f} SOL; no new copy buys "
                "until 00:00 UTC, sells continue"
            )

    # ----- chain
    def get_tx(self, sig: str) -> dict | None:
        doc = self.chain.call(
            "getTransaction",
            [
                sig,
                {
                    "encoding": "json",
                    "commitment": "confirmed",
                    "maxSupportedTransactionVersion": 1,
                },
            ],
        )
        return (doc or {}).get("result")

    def our_fill(self, sig: str | None, mint: str, tries: int = 10) -> dict | None:
        """Our side of our own swap, from its transaction; None if unreadable or failed."""
        if not sig or not self.owner:
            return None
        for i in range(tries):
            tx = self.get_tx(sig)
            if tx:
                d = wallet_delta(tx, self.owner, with_fee=True)
                if not d:
                    return None
                return {
                    "sol": d["sol"],
                    "raw": d["raw"].get(mint, 0),
                    "ui": d["tokens"].get(mint, 0.0),
                    "ts": tx.get("blockTime"),
                }
            time.sleep(2 if i < 5 else 4)
        return None

    def new_leader_sigs(self) -> list[dict]:
        """Leader signatures after the cursor, oldest first; [] when the read fails."""
        out: list[dict] = []
        before = None
        for _ in range(5):
            opts: dict = {"limit": 100, "commitment": "confirmed"}
            if self.cursor:
                opts["until"] = self.cursor
            if before:
                opts["before"] = before
            doc = self.chain.call("getSignaturesForAddress", [LEADER, opts])
            page = (doc or {}).get("result")
            if page is None:
                return []
            out += page
            if len(page) < 100 or not self.cursor:
                break
            before = page[-1]["signature"]
        return list(reversed(out))

    # ----- trading
    def leader_buy(self, lt: dict, sig: str, now: float) -> None:
        mint = lt["mint"]
        if lt["sol"] < MIN_LEADER_SOL:
            return
        if lt["ts"] and now - lt["ts"] > STALE_BUY_S:
            logger.warning(
                f"[skip] leader buy of {mint} is {now - lt['ts']:.0f}s old; not copying"
            )
            self.log_copy(
                {
                    "action": "skip",
                    "mint": mint,
                    "leader_sig": sig,
                    "leader_price": lt["price"],
                    "note": f"stale {now - lt['ts']:.0f}s",
                }
            )
            return
        why = self.buy_block(mint)
        if why:
            logger.warning(f"[skip] {mint}: {why}")
            self.log_copy(
                {
                    "action": "skip",
                    "mint": mint,
                    "leader_sig": sig,
                    "leader_price": lt["price"],
                    "note": why,
                }
            )
            return
        age_h, err = token_age_h(mint, time.time())
        if MAX_TOKEN_AGE_H > 0 and (
            err or (age_h is not None and age_h > MAX_TOKEN_AGE_H)
        ):
            why = (
                f"token age unreadable ({err})"
                if err
                else f"token age {age_h:.1f} h > {MAX_TOKEN_AGE_H:.0f} h"
            )
            logger.warning(f"[skip] {mint}: {why}")
            self.log_copy(
                {
                    "action": "skip",
                    "mint": mint,
                    "leader_sig": sig,
                    "leader_price": lt["price"],
                    "note": why,
                }
            )
            return
        if age_h is None:
            logger.warning(
                f"[age] {mint}: no date ({err or 'Jupiter has none'}); copying"
            )
        lt = lt | {"age_h": age_h}
        if lt["decimals"] is None:
            logger.warning(f"[skip] {mint}: decimals unknown")
            return
        if ENABLED:
            bal = self.chain.sol_balance(self.owner)
            if bal is None or bal / 1e9 < SIZE_SOL + RESERVE_SOL:
                shown = "unreadable" if bal is None else f"{bal / 1e9:.4f}"
                logger.warning(
                    f"[skip] {mint}: wallet {shown} SOL is under {SIZE_SOL + RESERVE_SOL}"
                )
                self.log_copy(
                    {
                        "action": "skip",
                        "mint": mint,
                        "leader_sig": sig,
                        "leader_price": lt["price"],
                        "note": f"wallet {shown} SOL",
                    }
                )
                return
        lamports = int(SIZE_SOL * 1e9)
        q = self.quote(WSOL, mint, lamports, SLIPPAGE_BPS)
        if not q:
            self.log_copy(
                {
                    "action": "skip",
                    "mint": mint,
                    "leader_sig": sig,
                    "leader_price": lt["price"],
                    "note": "no Jupiter quote",
                }
            )
            return
        q_price = SIZE_SOL / (int(q["outAmount"]) / 10 ** lt["decimals"])
        gap = q_price / lt["price"] - 1
        if gap > SLIPPAGE_BPS / 1e4:
            logger.warning(
                f"[skip] {mint}: quote {q_price:.3e} is {gap:+.1%} vs leader {lt['price']:.3e}"
            )
            self.log_copy(
                {
                    "action": "skip",
                    "mint": mint,
                    "leader_sig": sig,
                    "our_price": q_price,
                    "leader_price": lt["price"],
                    "vs_leader": round(gap, 4),
                    "note": f"quote {gap:+.1%} worse than {SLIPPAGE_BPS / 100:.0f}% limit",
                }
            )
            return
        if not ENABLED:
            fill = {
                "sol": -SIZE_SOL,
                "raw": int(q["outAmount"]),
                "ui": int(q["outAmount"]) / 10 ** lt["decimals"],
                "ts": time.time(),
            }
            self.add_fill(mint, lt, sig, None, "PAPER", fill)
            return
        sig_ours, status = self.swap(q)
        fill = (
            self.our_fill(sig_ours, mint) if sig_ours and status != "REVERTED" else None
        )
        if fill and fill["raw"] > 0:
            self.add_fill(mint, lt, sig, sig_ours, "SUCCESS", fill)
        elif sig_ours and status == "UNCONFIRMED" and fill is None:
            self.limbo[sig_ours] = {
                "mint": mint,
                "sol": SIZE_SOL,
                "t": time.time(),
                "leader_sig": sig,
                "leader_price": lt["price"],
                "leader_ts": lt["ts"],
                "decimals": lt["decimals"],
                "age_h": lt.get("age_h"),
            }
            logger.warning(f"[limbo] buy of {mint} unconfirmed; re-checking {sig_ours}")
            self.save()
        else:
            self.log_copy(
                {
                    "action": "buy",
                    "mint": mint,
                    "status": status,
                    "our_sig": sig_ours or "",
                    "leader_sig": sig,
                    "leader_price": lt["price"],
                    "note": "buy failed",
                }
            )
            logger.warning(f"[buy] {mint} failed: {status} {sig_ours}")

    def add_fill(
        self,
        mint: str,
        lt: dict,
        leader_sig: str,
        our_sig: str | None,
        status: str,
        fill: dict,
    ) -> None:
        """Book a landed buy into the coin's position."""
        cost = -fill["sol"]
        price = cost / fill["ui"] if fill["ui"] else None
        delay = (fill["ts"] - lt["ts"]) if fill.get("ts") and lt.get("ts") else None
        p = self.positions.setdefault(
            mint,
            {
                "mint": mint,
                "tokens": 0,
                "cost_sol": 0.0,
                "bought_sol": 0.0,
                "sold_sol": 0.0,
                "realized": 0.0,
                "buys": 0,
                "leader_buy_sol": 0.0,
                "leader_buy_tokens": 0.0,
                "leader_sell_sol": 0.0,
                "leader_sell_tokens": 0.0,
                "bought_ui": 0.0,
                "sold_ui": 0.0,
                "delays": [],
                "opened": time.time(),
                "decimals": lt["decimals"],
                "crash_hits": 0,
            },
        )
        p["tokens"] += fill["raw"]
        p["cost_sol"] += cost
        p["bought_sol"] += cost
        p["bought_ui"] += fill["ui"]
        p["buys"] += 1
        p["leader_buy_sol"] += lt["sol"]
        p["leader_buy_tokens"] += lt["tokens"]
        if delay is not None:
            p["delays"].append(delay)
        gap = (price / lt["price"] - 1) if price else None
        age_h = lt.get("age_h")
        age = "unknown" if age_h is None else f"{age_h:.1f} h"
        self.log_copy(
            {
                "action": "buy",
                "mint": mint,
                "status": status,
                "sol": round(cost, 6),
                "tokens": fill["ui"],
                "our_price": price,
                "leader_price": lt["price"],
                "vs_leader": None if gap is None else round(gap, 4),
                "delay_s": delay,
                "our_sig": our_sig or "",
                "leader_sig": leader_sig,
                "note": f"buy #{p['buys']} of this coin; age {age}",
            }
        )
        logger.warning(
            f"[buy] {mint} {cost:.4f} SOL @ {price} ({'' if gap is None else f'{gap:+.1%} '}"
            f"vs leader) delay {delay}s age {age}; open {len(self.positions)} "
            f"exposure {self.exposure():.2f} SOL"
        )
        self.save()

    def sell_share(
        self,
        mint: str,
        share: float,
        why: str,
        leader: dict | None = None,
        leader_sig: str = "",
    ) -> bool:
        """Sell share (0..1] of our position in mint; True when the sell landed."""
        p = self.positions.get(mint)
        if not p or p["tokens"] <= 0:
            return False
        full = share >= FULL_EXIT_SHARE
        if leader:
            p["leader_sell_sol"] += leader["sol"]
            p["leader_sell_tokens"] += leader["tokens"]
        unconfirmed: list[str] = list(p.get("unconfirmed_sells", []))
        for attempt, bps in enumerate(SELL_SLIPPAGE_BPS):
            held = (
                self.chain.token_balance(self.owner, mint) if ENABLED else p["tokens"]
            )
            late = None
            if held is not None and held < p["tokens"]:
                # An earlier attempt that came back UNCONFIRMED may have landed since:
                # book its proceeds and stop, or this call sells the share twice.
                for s in unconfirmed:
                    f = self.our_fill(s, mint, tries=3)
                    if f and f["raw"] < 0:
                        late = (s, f)
                        break
                if late is None and self.hand_sold(mint, held):
                    return True
            if late is not None:
                sig, fill = late
                status = "SUCCESS"
                sold_raw, got, ts = -fill["raw"], fill["sol"], fill["ts"]
                ui = -fill["ui"]
                unconfirmed.remove(sig)
                logger.warning(f"[sell] {mint} earlier attempt {sig} landed late")
            else:
                amount = p["tokens"] if full else max(1, int(p["tokens"] * share))
                q = self.quote(mint, WSOL, amount, bps)
                if not q:
                    time.sleep(3)
                    continue
            if late is not None:
                pass
            elif ENABLED:
                sig, status = self.swap(q)
                fill = (
                    self.our_fill(sig, mint) if sig and status != "REVERTED" else None
                )
                if fill and fill["raw"] < 0:
                    sold_raw, got, ts = -fill["raw"], fill["sol"], fill["ts"]
                    ui = -fill["ui"]
                else:
                    after = self.chain.token_balance(self.owner, mint)
                    if status == "REVERTED" or after is None or after >= p["tokens"]:
                        logger.warning(
                            f"[sell] {mint} attempt {attempt + 1} {status} {sig}"
                        )
                        if sig and status == "UNCONFIRMED":
                            unconfirmed.append(str(sig))
                        time.sleep(3)
                        continue
                    # Landed but its transaction is unreadable: count it at the quote.
                    sold_raw, ts = p["tokens"] - after, None
                    got = int(q["outAmount"]) / 1e9 * sold_raw / amount
                    ui = sold_raw / 10 ** (p.get("decimals") or 6)
                    logger.warning(
                        f"[sell] {mint} landed, transaction unreadable; booked at the quote"
                    )
            else:
                sig, status = None, "PAPER"
                sold_raw, got, ts = amount, int(q["outAmount"]) / 1e9, time.time()
                ui = amount / 10 ** (p.get("decimals") or 6)
            frac = min(1.0, sold_raw / p["tokens"])
            basis = p["cost_sol"] * frac
            pnl = got - basis
            p["tokens"] -= sold_raw
            p["cost_sol"] -= basis
            p["sold_sol"] += got
            p["sold_ui"] += ui
            p["realized"] += pnl
            p["unconfirmed_sells"] = unconfirmed[-9:]
            self.book(pnl)
            price = got / ui if ui else None
            lp = leader["price"] if leader else None
            delay = (ts - leader["ts"]) if leader and ts and leader.get("ts") else None
            self.log_copy(
                {
                    "action": "sell",
                    "mint": mint,
                    "status": status,
                    "sol": round(got, 6),
                    "tokens": ui,
                    "our_price": price,
                    "leader_price": lp,
                    "vs_leader": round(price / lp - 1, 4) if price and lp else None,
                    "delay_s": delay,
                    "pnl_sol": round(pnl, 6),
                    "day_pnl_sol": round(self.day_pnl, 6),
                    "our_sig": sig or "",
                    "leader_sig": leader_sig,
                    "note": f"{why}; sold {frac:.0%} of ours",
                }
            )
            logger.warning(
                f"[sell] {mint} {why}: {frac:.0%} for {got:.4f} SOL pnl {pnl:+.4f}; "
                f"today {self.day_pnl:+.4f} total {self.total_pnl:+.4f}"
            )
            if p["tokens"] <= 0 or (full and late is None):
                self.finish(mint, why)
            elif full:
                p["exit_pending"] = why  # a late partial landed; the rest still goes
            self.save()
            return True
        p["unconfirmed_sells"] = unconfirmed[-9:]
        if full:
            p["exit_pending"] = why
        logger.warning(
            f"[sell] {mint} {why}: gave up after {len(SELL_SLIPPAGE_BPS)} attempts"
            + (f"; retrying every {EXIT_RETRY_S}s" if full else "")
        )
        self.save()
        return False

    def hand_sold(self, mint: str, held: int) -> bool:
        """Take tokens Rock sold by hand out of the position at no P&L; True when none are left.

        held is the wallet's raw balance, below p["tokens"]. Hand sells are his call, so
        they count neither for nor against the copy trader: the sold share of the cost
        basis leaves with them. A zero balance is read twice, so one empty RPC answer
        cannot close a position that still holds tokens.
        """
        p = self.positions[mint]
        if held <= 0:
            time.sleep(2)
            again = self.chain.token_balance(self.owner, mint)
            if again is None or again > 0:
                return False
        gone = p["tokens"] - held
        seen = set(p.get("hand_sigs", []))
        found = self.hand_sales(mint, p["opened"] - 60, None, seen)
        sold_raw = min(gone, sum(r for r, _ in found.values()))
        got = sum(sol for _, sol in found.values())
        p["hand_sigs"] = sorted(seen | set(found))[-20:]
        frac = min(1.0, gone / p["tokens"])
        basis = p["cost_sol"] * frac
        # Tokens whose sale cannot be read leave at cost (no P&L).
        priced = basis * (sold_raw / gone) if gone else 0.0
        pnl = got - priced if sold_raw else 0.0
        p["tokens"] = held
        p["cost_sol"] -= basis
        p["sold_sol"] += got
        p["sold_ui"] += sold_raw / 10 ** (p.get("decimals") or 6)
        p["realized"] += pnl
        self.book(pnl)
        self.log_copy(
            {
                "action": "hand_sell",
                "mint": mint,
                "status": "SEEN",
                "sol": round(got, 6),
                "tokens": gone / 10 ** (p.get("decimals") or 6),
                "pnl_sol": round(pnl, 6),
                "day_pnl_sol": round(self.day_pnl, 6),
                "our_sig": ",".join(found),
                "note": f"sold by hand: {frac:.0%} of ours"
                + (
                    ""
                    if sold_raw >= gone
                    else f"; {1 - sold_raw / gone:.0%} of it unread, booked at cost"
                ),
            }
        )
        logger.warning(
            f"[hand] {mint} {frac:.0%} of ours sold by hand for {got:.4f} SOL pnl {pnl:+.4f}"
            + ("" if sold_raw >= gone else " (part unread, at cost)")
            + f"; today {self.day_pnl:+.4f} total {self.total_pnl:+.4f}"
        )
        if held <= 0:
            self.finish(mint, "sold by hand")
            return True
        self.save()
        return False

    def our_sigs(self) -> set[str]:
        """Signatures of this engine's own buys and sells, from copies.csv."""
        path = DATA / "copies.csv"
        if not path.exists():
            return set()
        with path.open(newline="") as f:
            return {
                s
                for r in csv.DictReader(f)
                if r.get("action") in ("buy", "sell")
                for s in (r.get("our_sig") or "").split(",")
                if s
            }

    def hand_sales(
        self, mint: str, since: float, until: float | None, skip: set[str]
    ) -> dict[str, tuple[int, float]]:
        """Sales of mint from our wallet that this engine did not send: {sig: (raw sold, SOL got)}.

        Reads the history of our associated token account for mint between since and
        until (unix seconds; None = now). SOL got includes fees and any rent refunded
        in the same transaction. A sale paid in something other than SOL is left out,
        as is anything unreadable; an empty answer means none could be read.
        """
        doc = self.chain.call("getAccountInfo", [mint, {"encoding": "base64"}])
        prog = (((doc or {}).get("result") or {}).get("value") or {}).get("owner")
        if not prog:
            return {}
        ata = str(
            Pubkey.find_program_address(
                [
                    bytes(Pubkey.from_string(self.owner)),
                    bytes(Pubkey.from_string(prog)),
                    bytes(Pubkey.from_string(mint)),
                ],
                Pubkey.from_string(ATA_PROGRAM),
            )[0]
        )
        doc = self.chain.call(
            "getSignaturesForAddress", [ata, {"limit": 100, "commitment": "confirmed"}]
        )
        ours = self.our_sigs() | skip
        out: dict[str, tuple[int, float]] = {}
        for e in (doc or {}).get("result") or []:
            sig, bt = e["signature"], e.get("blockTime") or 0
            if e.get("err") is not None or sig in ours or bt < since:
                continue
            if until is not None and bt > until:
                continue
            tx = self.get_tx(sig)
            d = wallet_delta(tx, self.owner, with_fee=True) if tx else None
            if not d:
                continue
            raw = -d["raw"].get(mint, 0)
            others = set(d["tokens"]) - {mint}
            if raw > 0 and d["sol"] > 0 and not others:
                out[sig] = (raw, d["sol"])
        return out

    def restate_history(self) -> None:
        """Re-book past coins sold by hand with what their hand sales got.

        Before hand sales were read, such a coin was booked as a total loss when the
        leader sold ("(none left)"), or briefly at no P&L ("sold by hand"). Each such closed.csv row is redone once: its correction
        goes into total P&L (not the day's count) and a row into restated.csv.
        """
        path = DATA / "closed.csv"
        if not ENABLED or not path.exists():
            return
        done = set(self.restated)
        with path.open(newline="") as f:
            rows = [
                r
                for r in csv.DictReader(f)
                if "(none left)" in (r.get("why") or "")
                or r.get("why") == "sold by hand"
            ]
        for r in rows:
            key = f"{r['mint']}@{r['time_utc']}"
            if key in done:
                continue
            opened = calendar.timegm(
                time.strptime(r["opened_utc"], "%Y-%m-%dT%H:%M:%SZ")
            )
            closed = calendar.timegm(time.strptime(r["time_utc"], "%Y-%m-%dT%H:%M:%SZ"))
            try:
                found = self.hand_sales(r["mint"], opened - 60, closed + 60, set())
            except Exception as exc:  # noqa: BLE001
                logger.warning(f"[restate] {r['mint']} unreadable: {exc!r}")
                continue
            got = sum(sol for _, sol in found.values())
            old = float(r["profit_sol"])
            new = float(r["sold_sol"] or 0) + got - float(r["bought_sol"] or 0)
            fix = new - old if found else 0.0
            self.total_pnl += fix
            self.restated.append(key)
            self._csv(
                "restated.csv",
                [
                    "time_utc",
                    "mint",
                    "closed_utc",
                    "old_profit",
                    "hand_sol",
                    "new_profit",
                    "correction",
                    "sigs",
                ],
                {
                    "mint": r["mint"],
                    "closed_utc": r["time_utc"],
                    "old_profit": round(old, 6),
                    "hand_sol": round(got, 6),
                    "new_profit": round(old + fix, 6),
                    "correction": round(fix, 6),
                    "sigs": ",".join(found),
                },
            )
            logger.warning(
                f"[restate] {r['mint']} closed {r['time_utc']}: hand sales got {got:.4f} SOL; "
                f"profit {old:+.4f} -> {old + fix:+.4f}"
                + ("" if found else " (no sale found; left as is)")
                + f"; total {self.total_pnl:+.4f}"
            )
            self.save()

    def finish(self, mint: str, why: str) -> None:
        """Close out a coin: closed.csv row, drop the position, refund the token account's rent."""
        p = self.positions.pop(mint, None)
        if not p:
            return
        lb, ls = p["leader_buy_tokens"], p["leader_sell_tokens"]
        self.log_closed(
            {
                "mint": mint,
                "opened_utc": time.strftime(
                    "%Y-%m-%dT%H:%M:%SZ", time.gmtime(p["opened"])
                ),
                "buys": p["buys"],
                "bought_sol": round(p["bought_sol"], 6),
                "sold_sol": round(p["sold_sol"], 6),
                "avg_buy_price": p["bought_sol"] / p["bought_ui"]
                if p["bought_ui"]
                else None,
                "avg_sell_price": p["sold_sol"] / p["sold_ui"]
                if p["sold_ui"]
                else None,
                "leader_avg_buy": p["leader_buy_sol"] / lb if lb else None,
                "leader_avg_sell": p["leader_sell_sol"] / ls if ls else None,
                "avg_delay_s": round(sum(p["delays"]) / len(p["delays"]), 1)
                if p["delays"]
                else None,
                "profit_sol": round(p["realized"], 6),
                "why": why,
            }
        )
        logger.warning(f"[closed] {mint} profit {p['realized']:+.4f} SOL ({why})")
        self.save()
        if ENABLED:
            self.close_token_account(mint)

    def close_token_account(self, mint: str) -> None:
        """Close our empty token account(s) for mint to get the rent back; failures only log."""
        try:
            doc = self.chain.call(
                "getTokenAccountsByOwner",
                [
                    self.owner,
                    {"mint": mint},
                    {"encoding": "jsonParsed", "commitment": "confirmed"},
                ],
            )
            accs = ((doc or {}).get("result") or {}).get("value") or []
            owner = Pubkey.from_string(self.owner)
            ixs = []
            for a in accs:
                if (
                    int(a["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"])
                    != 0
                ):
                    continue
                ixs.append(
                    Instruction(
                        Pubkey.from_string(a["account"]["owner"]),
                        bytes([9]),
                        [
                            AccountMeta(
                                Pubkey.from_string(a["pubkey"]),
                                is_signer=False,
                                is_writable=True,
                            ),
                            AccountMeta(owner, is_signer=False, is_writable=True),
                            AccountMeta(owner, is_signer=True, is_writable=False),
                        ],
                    )
                )
            if not ixs:
                return
            bh = self.chain.call("getLatestBlockhash", [{"commitment": "confirmed"}])
            blockhash = Hash.from_string(bh["result"]["value"]["blockhash"])
            msg = MessageV0.try_compile(owner, ixs, [], blockhash)
            tx = VersionedTransaction(msg, [self.kp])
            sig = self.chain.send(base64.b64encode(bytes(tx)).decode())
            logger.info(f"[rent] closed {len(ixs)} empty account(s) for {mint}: {sig}")
        except Exception as e:  # noqa: BLE001
            logger.warning(
                f"[rent] could not close {mint}'s token account: {type(e).__name__} {e}"
            )

    def check_limbo(self, now: float) -> None:
        for sig, b in list(self.limbo.items()):
            fill = self.our_fill(sig, b["mint"], tries=1)
            if fill and fill["raw"] > 0:
                self.limbo.pop(sig)
                lt = {
                    "sol": 0.0,
                    "tokens": 0.0,
                    "price": b["leader_price"],
                    "ts": b["leader_ts"],
                    "decimals": b["decimals"],
                    "age_h": b.get("age_h"),
                }
                self.add_fill(b["mint"], lt, b["leader_sig"], sig, "LANDED", fill)
            elif self.chain.status(sig) == "REVERTED" or now - b["t"] > LIMBO_S:
                self.limbo.pop(sig)
                self.log_copy(
                    {
                        "action": "buy",
                        "mint": b["mint"],
                        "status": "DROPPED",
                        "our_sig": sig,
                        "leader_sig": b["leader_sig"],
                        "note": "unconfirmed buy never landed",
                    }
                )
                logger.warning(f"[limbo] buy of {b['mint']} never landed; dropped")
                self.save()

    def check_crashes(self) -> None:
        """Sell any position whose sell quote is down CRASH from its cost on CRASH_CONFIRM checks."""
        for mint, p in list(self.positions.items()):
            if p["tokens"] <= 0 or p["cost_sol"] <= 0:
                continue
            if ENABLED and not p.get("unconfirmed_sells"):
                held = self.chain.token_balance(self.owner, mint)
                if (
                    held is not None
                    and held < p["tokens"]
                    and self.hand_sold(mint, held)
                ):
                    continue
            q = self.quote(mint, WSOL, p["tokens"], SELL_SLIPPAGE_BPS[0])
            if not q:
                continue
            value = int(q["outAmount"]) / 1e9
            if value <= (1 - CRASH) * p["cost_sol"]:
                p["crash_hits"] = p.get("crash_hits", 0) + 1
                logger.warning(
                    f"[crash] {mint} worth {value:.4f} vs cost {p['cost_sol']:.4f} "
                    f"({p['crash_hits']}/{CRASH_CONFIRM})"
                )
                if p["crash_hits"] >= CRASH_CONFIRM:
                    self.sell_share(
                        mint,
                        1.0,
                        f"down {1 - value / p['cost_sol']:.0%}, leader still holds",
                    )
            else:
                p["crash_hits"] = 0
        self.save()

    def retry_exits(self) -> None:
        """Retry every full exit that gave up earlier."""
        for mint, p in list(self.positions.items()):
            why = p.get("exit_pending")
            if why:
                self.sell_share(
                    mint, 1.0, why if why.startswith("retry") else f"retry {why}"
                )

    def handle(self, entry: dict, now: float) -> bool:
        """Act on one leader signature; False when its transaction is not readable yet."""
        sig = entry["signature"]
        if entry.get("err") is not None:
            return True
        tx = self.get_tx(sig)
        if not tx:
            return False
        lt = leader_trade(tx, LEADER)
        if not lt:
            return True
        detected = now - lt["ts"] if lt["ts"] else None
        logger.info(
            f"[leader] {lt['side']} {lt['mint']} {lt['sol']:.3f} SOL share {lt['share']:.0%} "
            f"on {lt['dex']} (seen after {detected}s)"
        )
        if lt["side"] == "buy":
            self.leader_buy(lt, sig, now)
        elif lt["mint"] in self.positions:
            self.sell_share(
                lt["mint"],
                lt["share"],
                "leader sold all"
                if lt["share"] >= FULL_EXIT_SHARE
                else f"leader sold {lt['share']:.0%}",
                lt,
                sig,
            )
        return True

    def step(self, now: float) -> None:
        self.roll_day(now)
        fresh = self.new_leader_sigs()
        if fresh:
            self.queue += [dict(e, seen=now) for e in fresh]
            self.cursor = fresh[-1]["signature"]
            self.save()
        while self.queue:
            e = self.queue[0]
            if not self.handle(e, time.time()):
                if time.time() - e["seen"] < TX_WAIT_S:
                    break  # keep order: a later sell must not run before this buy
                logger.warning(
                    f"[leader] {e['signature']} unreadable for {TX_WAIT_S}s; skipped"
                )
            self.queue.pop(0)
        if self.limbo:
            self.check_limbo(now)
        if self.positions and now - self.last_crash_check >= CRASH_CHECK_S:
            self.last_crash_check = now
            self.check_crashes()
        if self.positions and now - self.last_exit_retry >= EXIT_RETRY_S:
            self.last_exit_retry = now
            self.retry_exits()

    def run(self) -> None:
        bal = self.chain.sol_balance(self.owner) if self.owner else None
        logger.warning(
            f"copylive {'LIVE' if ENABLED else 'PAPER'} following {LEADER} wallet {self.owner} "
            f"balance {'unknown' if bal is None else f'{bal / 1e9:.4f}'} SOL size {SIZE_SOL} "
            f"open {len(self.positions)} exposure {self.exposure():.2f} today {self.day_pnl:+.4f} "
            f"total {self.total_pnl:+.4f}"
        )
        if not self.cursor:
            # First start: begin from the leader's newest swap; nothing before it is copied.
            doc = self.chain.call(
                "getSignaturesForAddress",
                [LEADER, {"limit": 1, "commitment": "confirmed"}],
            )
            page = (doc or {}).get("result") or []
            self.cursor = page[0]["signature"] if page else None
            self.save()
            logger.warning(f"[start] following from {self.cursor}")
        last_status = 0.0
        while True:
            now = time.time()
            try:
                self.step(now)
                if now - last_status >= 600:
                    last_status = now
                    logger.info(
                        f"[status] open {len(self.positions)} exposure {self.exposure():.2f} SOL "
                        f"today {self.day_pnl:+.4f} total {self.total_pnl:+.4f}"
                    )
            except Exception:  # noqa: BLE001
                logger.exception("[step] failed")
            time.sleep(POLL_S)


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    install_secret_redaction()
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    fh = logging.handlers.RotatingFileHandler(
        DATA / "engine.log", maxBytes=10_000_000, backupCount=3
    )
    for h in (logging.StreamHandler(sys.stdout), fh):
        h.setFormatter(fmt)
        root.addHandler(h)
    kp = fl.load_keypair() if ENABLED and os.environ.get("SOLANA_PRIVATE_KEY") else None
    if ENABLED and kp is None:
        raise SystemExit("COPYLIVE_ENABLED=1 needs SOLANA_PRIVATE_KEY")
    eng = CopyLive(kp)
    eng.load()
    eng.restate_history()
    eng.run()


if __name__ == "__main__":
    main()
