"""Dec 11: check whether GeckoTerminal's free API gives top holders / top traders for a token (read-only)."""
import os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import copy_wallets as cw
m = "6p6xgHyF7AeE6TZkSmFsko444wqoP15icUSqi2jfGiPN"
for p in (f"/tokens/{m}/top_holders", f"/tokens/{m}/top_traders", f"/tokens/{m}/info"):
    js = cw.http(cw.GT + p, gap=2.5, tries=2)
    print(p, "->", str(js)[:1500], flush=True)
import json
b = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "getTokenLargestAccounts", "params": [m]}).encode()
for u in (cw.RPC, cw.RPC_FALLBACK):
    import urllib.request
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, data=b, headers={"Content-Type": "application/json", "User-Agent": "curl/8"}), timeout=40)
        print(u, r.read(600), flush=True)
    except Exception as e:
        print(u, "ERR", e, getattr(e, "read", lambda: b"")()[:300], flush=True)
