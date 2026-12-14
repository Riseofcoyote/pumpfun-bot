import os, runpy
os.environ["WALLETS"] = "4cczyQHqxCXvmPkFRAfAA1KH78hvJRWtW8RM7dF8uzBB,EtcypjU3iERqtNZGmTa5jQ1qSyQvTN6KX6Fet7m2KyAj"
runpy.run_path(os.path.join(os.path.dirname(os.path.abspath(__file__)), "grade_fresh.py"), run_name="__main__")
