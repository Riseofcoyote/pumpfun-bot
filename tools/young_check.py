"""One-off: run the paper copy report (with the under-12h section) on the latest events artifact."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_paper_report as r
r.main("prev/events.jsonl")
