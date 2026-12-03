"""Dec 3 review: wallets from a week of trending snapshots (rest of the list, and copy tests). Read-only, paper only."""
import os, sys
os.environ.setdefault("MAX_TX", "1200")
os.environ.setdefault("SLOW_BUDGET", "900")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_month
copy_month.run("snap_r0")
