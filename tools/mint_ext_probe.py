"""Read-only: each mint's token program, authorities and Token-2022 extensions.

Usage: mint_ext_probe.py MINT [MINT ...]. Public mainnet RPC; moves no funds.
"""

import json
import sys
import urllib.request

RPC = "https://api.mainnet-beta.solana.com"


def rpc(method: str, params: list) -> dict:
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    ).encode()
    req = urllib.request.Request(
        RPC, data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=20) as r:  # noqa: S310
        return json.loads(r.read())


for mint in sys.argv[1:]:
    v = rpc("getAccountInfo", [mint, {"encoding": "jsonParsed"}])["result"]["value"]
    if not v:
        print(mint, "no account")
        continue
    info = (v["data"].get("parsed") or {}).get("info", {})
    exts = info.get("extensions") or []
    print(mint, "program", v["owner"])
    print("  mintAuthority", info.get("mintAuthority"),
          "freezeAuthority", info.get("freezeAuthority"), "supply", info.get("supply"))
    for e in exts:
        print("  ext", json.dumps(e)[:300])
