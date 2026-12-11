"""Dec 11: PumpHunter test with N_REPLAY=0 (safety copy in case the full run runs out of time). Read-only."""
import os, runpy
os.environ["N_REPLAY"] = "0"
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "pumphunter_test.py"), run_name="__main__")
