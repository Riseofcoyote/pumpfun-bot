"""Smoke test of copy_paper.py on the last 3 hours, without touching its saved state."""
import os, sys, time
os.environ["START_TS"] = str(int(time.time()) - 3 * 3600)
os.environ["RUN_MINUTES"] = "25"
os.environ["PREV_EVENTS"] = "/nonexistent"
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_paper, copy_paper_report
copy_paper.START = int(os.environ["START_TS"])
copy_paper.DEADLINE = time.time() + 25 * 60
copy_paper.main()
copy_paper_report.main()
