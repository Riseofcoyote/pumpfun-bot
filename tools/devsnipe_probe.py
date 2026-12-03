"""Probe which free sources give pump.fun dev histories and first-seconds trades. Read-only."""
import json, urllib.request
MINT = "8ov9cKERMTEpcw8CU7UMAd85YyBfYiqz26M4rC1MbRCv"
UA = {"User-Agent": "Mozilla/5.0", "Accept": "application/json", "Origin": "https://pump.fun"}
def show(name, url):
    try:
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=20) as r:
            body = r.read().decode("utf-8", "replace")
        print(f"== {name} {r.status} {len(body)}\n{body[:900]}\n", flush=True)
        return body
    except Exception as e:
        print(f"== {name} FAIL {e!r}\n", flush=True)
j = show("jup token", f"https://lite-api.jup.ag/tokens/v2/search?query={MINT}")
dev = None
try:
    dev = json.loads(j)[0].get("dev")
except Exception:
    pass
print("dev", dev)
show("pump coin", f"https://frontend-api-v3.pump.fun/coins/{MINT}")
if dev:
    show("pump user created", f"https://frontend-api-v3.pump.fun/coins/user-created-coins/{dev}?offset=0&limit=20&includeNsfw=true")
show("pump trades", f"https://frontend-api-v3.pump.fun/trades/all/{MINT}?limit=50&offset=0&minimumSize=0")
show("swap api trades", f"https://swap-api.pump.fun/v2/coins/{MINT}/trades?limit=50&cursor=0")
show("gecko trades", f"https://api.geckoterminal.com/api/v2/networks/solana/tokens/{MINT}/pools")
