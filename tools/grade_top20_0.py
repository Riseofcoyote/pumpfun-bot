"""Dec 11: grade top-20-coin wallet survivors 0..1 (10+ SOL, under 100 tx a day). Read-only."""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("MAX_TX", "300")
import grade_wallets
surv = json.load(open(os.path.join(HERE, "data", "top20_survivors.json")))[0:2]
grade_wallets.run({f"{s['wallet'][:8]} ({s['sol']} SOL, {s['tx_day']} tx/day, {s['src'][0]})": s["wallet"] for s in surv})
