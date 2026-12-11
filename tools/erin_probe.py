"""Dec 11: look at the Erin-Blockchain pump.fun launches dataset's files and first rows (read-only data, no code run)."""
import json, urllib.request
def get(u, n=4000):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "curl/8"}), timeout=60) as r:
            b = r.read(n)
        print(f"== {u}\n{b.decode('utf-8', 'replace')}\n", flush=True)
    except Exception as e:
        print(f"== {u} FAILED {e}", flush=True)
for u in ["https://huggingface.co/api/datasets/Erin-Blockchain/solana-pumpfun-launches",
          "https://datasets-server.huggingface.co/info?dataset=Erin-Blockchain/solana-pumpfun-launches",
          "https://datasets-server.huggingface.co/splits?dataset=Erin-Blockchain/solana-pumpfun-launches",
          "https://api.github.com/repos/Erin-Blockchain/solana-pumpfun-launches/contents"]:
    get(u, 6000)
