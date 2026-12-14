import os, runpy
os.environ["SHARD"] = "3"
os.environ["NSHARDS"] = "4"
os.environ["HOLDS"] = "900,1800,3600,7200,14400"
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "hold_test.py"), run_name="__main__")
