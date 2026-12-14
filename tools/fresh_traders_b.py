import os, runpy
os.environ["POOL_SRC"] = "dexes/pumpswap/pools?sort=h24_volume_usd_desc"
os.environ["PAGES"] = "10"
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "fresh_traders.py"), run_name="__main__")
