"""Dec 11: grade wallets with lovgolf/solana-copytrade-wallet-grader (Rock said "Run it").

Read-only: the grader reads public Solana RPC and GeckoTerminal candles with the standard
library, holds no keys and signs nothing. It is cloned at a pinned commit that was read
before use. Settings follow Rock's copy size: 0.25 SOL a buy.
"""
import os
import subprocess
import sys
import tempfile

REPO = "https://github.com/lovgolf/solana-copytrade-wallet-grader"
COMMIT = "096bd53ca75649a78c3d9c25c779aa6d72ec953f"

GROUPS = [
    {"Bqj8pSbj (paper copy)": "Bqj8pSbjZR5QNfDKxUMi2AHPowDyhj8eRoFdNEqwAX7q",
     "68wNYWFa (paper copy)": "68wNYWFaWijcbKgPdURfDPSZD4kRzNGP7kJopchm2HA4",
     "8KJTD7qM (paper copy)": "8KJTD7qM1L2btnjd2mYcnXBXP1AcrnPuw6XZJ3Zh3FxG"},
    {"ApEGuisw (paper copy, GMGN)": "ApEGuiswTn6o6p79AUUbN574GzQaq3biq1is6Lddqq3",
     "GkqnbJYm (GMGN)": "GkqnbJYmDKpMRxELdbRuGqMkGgPm1DbnFzLE1v5yLJ6E",
     "5ei9tMQf (GMGN)": "5ei9tMQft2rKHmN2juxe8zQ4XyLa3p6ZqCPqGm391Qp7"},
    {"9H692HgE (GMGN)": "9H692HgE1fM9MGmGcrQdVGDRK1tPe1bPtiGwnwkPJV6L",
     "2T5NgDDi (Kolscan)": "2T5NgDDidkvhJQg8AHDi74uCFwgp25pYFMRZXBaCUNBH"},
]


def run(group):
    wallets = group if isinstance(group, dict) else GROUPS[group]
    d = tempfile.mkdtemp(prefix="grader_")
    subprocess.run(["git", "init", "-q", d], check=True)
    subprocess.run(["git", "-C", d, "fetch", "-q", "--depth", "1", REPO, COMMIT], check=True)
    subprocess.run(["git", "-C", d, "checkout", "-q", "FETCH_HEAD"], check=True)
    head = subprocess.run(["git", "-C", d, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    assert head == COMMIT, head
    for name, w in wallets.items():
        print(f"\n######## {name}", flush=True)
        r = subprocess.run([sys.executable, "-m", "wallet_grader", w, "--max-tx", os.environ.get("MAX_TX", "500"),
                            "--market-prices", "--copy-size-sol", "0.25"],
                           cwd=d, capture_output=True, text=True, timeout=40 * 60)
        print(r.stdout, flush=True)
        if r.returncode:
            print("exit", r.returncode, r.stderr[-1500:], flush=True)


if __name__ == "__main__":
    run(int(sys.argv[1]) if len(sys.argv) > 1 else 0)
