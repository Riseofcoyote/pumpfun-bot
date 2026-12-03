"""Probe GeckoTerminal second candles and trades on pump.fun bonding curves. Read-only."""
import json, sys, time, urllib.request
sys.path.insert(0, "src")
from devwatch.engine import curve_address
GT = "https://api.geckoterminal.com/api/v2/networks/solana"
def get(url):
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "curl/8.5.0", "Accept": "application/json"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read())
    except Exception as e:
        return {"err": repr(e)}
for mint in ["8ov9cKERMTEpcw8CU7UMAd85YyBfYiqz26M4rC1MbRCv"]:
    cv = curve_address(mint)
    print("curve", cv)
    p = get(f"{GT}/pools/{cv}"); print("pool", json.dumps(p)[:600]); time.sleep(2.2)
    for tf, ag in [("second", 1), ("second", 15), ("minute", 1)]:
        o = get(f"{GT}/pools/{cv}/ohlcv/{tf}?aggregate={ag}&limit=1000&currency=usd")
        l = ((o.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
        print(tf, ag, "n", len(l), "first", l[-1:] , "err", o.get("err") or o.get("errors")); time.sleep(2.2)
    t = get(f"{GT}/pools/{cv}/trades?trade_volume_in_usd_greater_than=0")
    d = t.get("data") or []
    print("trades n", len(d), json.dumps(d[-1:])[:700], t.get("err")); time.sleep(2.2)
# a fresh curve: newest pump-fun pools
n = get(f"{GT}/dexes/pump-fun/pools?page=1")
print("pumpfun dex pools", len(n.get("data") or []), (n.get("err") or ""))
for x in (n.get("data") or [])[:2]:
    a = x["attributes"]; print(a["address"], a["name"], a["pool_created_at"])
    o = get(f"{GT}/pools/{a['address']}/ohlcv/second?aggregate=1&limit=1000&currency=usd"); time.sleep(2.2)
    l = ((o.get("data") or {}).get("attributes") or {}).get("ohlcv_list") or []
    print(" sec candles", len(l), l[-3:], o.get("errors"))
