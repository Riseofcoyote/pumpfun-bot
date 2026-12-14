import os, runpy
os.environ["POOL_SRC"] = "trending_pools?duration=1h"
os.environ["PAGES"] = "10"
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fresh_traders.py"), run_name="__main__")
