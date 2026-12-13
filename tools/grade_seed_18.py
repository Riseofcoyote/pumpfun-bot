import os, runpy
os.environ["SHARD"] = "18"
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "grade_seed.py"), run_name="__main__")
