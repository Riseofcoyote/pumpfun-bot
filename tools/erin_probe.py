"""Dec 11: read the Erin-Blockchain pump.fun launches data card and first CSV rows (data only, nothing run)."""
import urllib.request
B = "https://raw.githubusercontent.com/Erin-Blockchain/solana-pumpfun-launches/main/"
def get(u, n):
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "curl/8"}), timeout=60) as r:
        return r.read(n).decode("utf-8", "replace")
print(get(B + "DATA_CARD.md", 8000))
print(get(B + "README.md", 4000))
print("\n".join(get(B + "solana_launches_public.csv", 6000).splitlines()[:8]))
