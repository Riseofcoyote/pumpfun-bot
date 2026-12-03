"""Dec 3 review: score wallets seen in 3+ trending snapshots (Nov 26-Dec 2) on recent history. Read-only, paper only."""
import os, sys
os.environ.setdefault("MAX_TX", "1500")
os.environ.setdefault("SLOW_BUDGET", "1200")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_month
copy_month.run("snap_10")
