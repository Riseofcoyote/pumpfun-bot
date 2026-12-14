import os, runpy
os.environ["SHARD"] = "0"
os.environ["NSHARDS"] = "4"
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hold_test.py"), run_name="__main__")
