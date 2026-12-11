"""Dec 11: grade one wallet that timed out at 500 transactions; 300 this time. Read-only."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.setdefault("MAX_TX", "300")
import grade_wallets
grade_wallets.run({"8KJTD7qM (paper copy)": "8KJTD7qM1L2btnjd2mYcnXBXP1AcrnPuw6XZJ3Zh3FxG"})
