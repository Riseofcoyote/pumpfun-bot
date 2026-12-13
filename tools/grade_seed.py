"""Dec 13: grade seed-list survivors (10+ SOL, under 100 tx a day, active), 4 per job by SHARD. Read-only."""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("MAX_TX", "200")
import grade_wallets
k = int(os.environ["SHARD"])
surv = json.load(open(os.path.join(HERE, "data", "seed_survivors.json")))[4 * k:4 * k + 4]
grade_wallets.run({f"{s['wallet'][:8]} {s['name'] or s['src']} ({s['sol']} SOL, {s['tx_day']} tx/day, kolscan 30d {s['profit_30d_sol']})": s["wallet"] for s in surv})
