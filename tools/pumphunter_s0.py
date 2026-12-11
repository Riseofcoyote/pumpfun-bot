"""Dec 11: PumpHunter replay shard 0 (40 lookalike picks + 40 random, no overlap between shards). Read-only."""
import os, runpy
os.environ["N_REPLAY"] = "40"
os.environ["SHARD"] = "0"
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pumphunter_test.py"), run_name="__main__")
