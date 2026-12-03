"""Print Hyperliquid funding for the carry coins and flag any worth a carry trade.

A coin is flagged when its average funding over the last FLAG_HOURS is above
FLAG_APR: then long spot + short perp earns clearly more than lending stablecoins.
Writes alert.md (only when something is flagged) for the workflow to open an issue.

Run from the repo root: python -u tools/funding_alert.py
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from carry_majors_backtest import H_PER_YEAR, funding_history  # noqa: E402

COINS = ["BTC", "ETH", "SOL", "HYPE"]
FLAG_APR = 0.20
FLAG_HOURS = 72


def main() -> None:
    start = int((time.time() - 8 * 86400) * 1000)
    flagged = []
    print(f"{'coin':6} {'24h':>7} {'72h':>7} {'7d':>7}  (APR paid to shorts)")
    for c in COINS:
        rows = funding_history(c, start)
        rs = [r for _, r in rows]
        if len(rs) < FLAG_HOURS:
            print(f"{c:6} only {len(rs)} hours of data")
            continue

        def apr(n: int) -> float:
            return sum(rs[-n:]) / len(rs[-n:]) * H_PER_YEAR

        print(f"{c:6} {apr(24)*100:6.1f}% {apr(72)*100:6.1f}% {apr(168)*100:6.1f}%")
        if apr(FLAG_HOURS) > FLAG_APR:
            flagged.append((c, apr(24), apr(FLAG_HOURS), apr(168)))
    if flagged:
        lines = [
            f"Funding on Hyperliquid has averaged over {FLAG_APR*100:.0f}% a year for "
            f"{FLAG_HOURS} h on: " + ", ".join(c for c, *_ in flagged) + ".",
            "",
            "| coin | 24 h | 72 h | 7 d |",
            "|---|---|---|---|",
            *[f"| {c} | {a:.0%} | {b:.0%} | {d:.0%} |" for c, a, b, d in flagged],
            "",
            "A carry trade (hold the coin, short the same amount of its perp) would earn about "
            "this rate minus ~0.3% to open and close. The backtest (tools/carry_majors_backtest.py) "
            "averaged 3-5% a year in normal markets. Nothing has been traded; this is a heads-up.",
        ]
        Path("alert.md").write_text("\n".join(lines) + "\n")
        print("\nFLAGGED: " + ", ".join(c for c, *_ in flagged))


if __name__ == "__main__":
    main()
