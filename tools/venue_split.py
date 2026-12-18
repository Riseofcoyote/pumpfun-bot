"""Read-only: Bqj8's paper copy (1 min late) split by the venue of its first buy of each coin."""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_paper_report as r
W = r.YOUNG_WALLET
ev = sorted((json.loads(x) for x in open("prev/events.jsonl") if x.strip()), key=lambda e: e["slot"])
ev = [e for e in ev if e["wallet"] == W]
first = {}
for e in ev:
    if e["side"] == "buy":
        first.setdefault(e["mint"], (e.get("dex") or "other", e["ts"]))
for lo, label in ((0, "whole test"), (r.FORWARD_FROM, "since Dec 15 20:00Z")):
    for v in ("pumpfun", "pumpswap", "other"):
        sub = [e for e in ev if e["mint"] in first and first[e["mint"]][0] == v and first[e["mint"]][1] >= lo]
        for name, d, n, wins, real, n_open, ov, spent, missed in (r.run(sub) if sub else []):
            if d == "1m":
                print(f"{label:20} {v:9} closed {n:3d} win {100*wins/max(n,1):3.0f}% realized {real:+.3f} open {n_open} {ov:+.3f}")
