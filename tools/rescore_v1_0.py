"""Dec 11: rescore wallets that read as 0 coins before the version-1 transaction fix. Read-only."""
import os, sys
os.environ.setdefault("MAX_TX", "1500")
os.environ.setdefault("SLOW_BUDGET", "1200")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_month
copy_month.run("v1_0")
