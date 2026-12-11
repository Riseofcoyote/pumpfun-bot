"""Dec 11: grade one wallet that timed out at 500 transactions; 300 this time. Read-only."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAX_TX", "300")
import grade_wallets
grade_wallets.run({"GkqnbJYm (GMGN)": "GkqnbJYmDKpMRxELdbRuGqMkGgPm1DbnFzLE1v5yLJ6E"})
