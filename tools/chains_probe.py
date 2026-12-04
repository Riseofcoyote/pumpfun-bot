# Paper research only: check that GeckoTerminal covers new meme pools on Sui and Base.
import json, time, urllib.request
B = "https://api.geckoterminal.com/api/v2/"
def get(u):
    for _ in range(6):
        try:
            with urllib.request.urlopen(urllib.request.Request(u, headers={"Accept": "application/json"}), timeout=30) as r:
                return json.load(r)
        except Exception as e:
            print("retry", u, e); time.sleep(5)
    return None
nets = []
for p in range(1, 12):
    d = get(B + f"networks?page={p}"); time.sleep(2.4)
    if not d or not d.get("data"): break
    nets += [x["id"] for x in d["data"]]
print("NETS", [n for n in nets if "sui" in n or "base" in n])
for net in ["sui-network", "base"]:
    d = get(B + f"networks/{net}/new_pools?page=1"); time.sleep(2.4)
    rows = (d or {}).get("data", [])
    print("NEW", net, len(rows))
    for x in rows[:8]:
        a = x["attributes"]; dex = x["relationships"]["dex"]["data"]["id"]
        print("  ", a["name"], dex, a["pool_created_at"], "liq", a.get("reserve_in_usd"), "vol24", (a.get("volume_usd") or {}).get("h24"))
    if rows:
        pool = rows[0]["attributes"]["address"]
        o = get(B + f"networks/{net}/pools/{pool}/ohlcv/minute?aggregate=1&limit=100"); time.sleep(2.4)
        print("OHLCV", net, len((o or {}).get("data", {}).get("attributes", {}).get("ohlcv_list", [])))
    t = get(B + f"networks/{net}/trending_pools?page=1"); time.sleep(2.4)
    print("TREND", net, [(x["attributes"]["name"], x["relationships"]["dex"]["data"]["id"]) for x in (t or {}).get("data", [])[:10]])
