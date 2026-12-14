import os, runpy
os.environ["WALLETS"] = "4SzuJDcPRFt6oAB4Qz1zLxY8okFJuv7YhFNmutfWXFnY"
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "grade_fresh.py"), run_name="__main__")
