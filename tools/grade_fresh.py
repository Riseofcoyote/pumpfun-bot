"""Dec 14: grade trending-coin flipper survivors. Read-only."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAX_TX", "300")
import grade_wallets
W = os.environ.get("WALLETS", "6dbGw4fJEbjmeTaLRS4BzLjvhyiWCNxMt5BNs1CkvCsF").split(",")
grade_wallets.run({f"{w[:8]} (trending flipper)": w for w in W})
