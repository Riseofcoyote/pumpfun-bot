import json, os, runpy
os.environ["RULES"] = json.dumps([
    {"name": "baseline: any coin 12h+ old", "conds": [["age_h", ">=", 12]]},
    {"name": "rock: 12h+, $10k-$300k", "conds": [["age_h", ">=", 12], ["mcap_usd", ">=", 10000], ["mcap_usd", "<=", 300000]]},
    {"name": "rock + 24h volume under $200k", "conds": [["age_h", ">=", 12], ["mcap_usd", ">=", 10000], ["mcap_usd", "<=", 300000], ["vol24h", "<=", 200000]]},
    {"name": "rock + 24h volume under $50k", "conds": [["age_h", ">=", 12], ["mcap_usd", ">=", 10000], ["mcap_usd", "<=", 300000], ["vol24h", "<=", 50000]]},
])
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "profile_backtest.py"), run_name="__main__")
