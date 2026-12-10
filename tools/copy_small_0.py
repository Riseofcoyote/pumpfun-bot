"""Dec 10: score Rock's small-ticket wallet candidates on 30 days, with paper copy test. Read-only."""
import os, sys
os.environ.setdefault("MAX_TX", "1500")
os.environ.setdefault("SLOW_BUDGET", "1200")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_month
copy_month.run("small_0")
