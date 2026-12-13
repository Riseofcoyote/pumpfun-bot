"""Dec 13: seed wallet prefilter shard 2 of 3. Read-only."""
import os, runpy
os.environ["SHARD"] = "2"
os.environ["NSHARDS"] = "3"
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "seed_prefilter.py"), run_name="__main__")
