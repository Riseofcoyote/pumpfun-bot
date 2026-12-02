"""Check the Grokbot video replay ("Hall of Fame Holdings") against real 1-minute candles.
Out-of-sample run: trades replayed on the Dec 1-2 snapshots, after the rules were picked.
The snapshot replay only sees a coin while it is on a trending/volume list, so a coin that
dumps and drops off looks frozen at its last price. This fetches GeckoTerminal 1-minute
candles for each replayed trade and re-scores it: stop -20 pct / take profit +60 pct touched
inside any candle (stop assumed first if both), else sell at the close 60 minutes after entry.
Read-only, public market data, paper only."""
import json, time, urllib.request, statistics

TRADES = [["78e3sozMxxvugm13Ta8Eqviy3sR9o8MtG1DhYtHvDkZH", 1796083412, "Avengers"], ["Hes2PRBxtSMkCMvj1F8vLhmj4oc6bqusNpTtWFq76ZD8", 1796087366, "\ud83d\udfe2"], ["5XM1TxkJWJJVfYQsBtCVZfb7ABgWoozYxbh6poXVcQtQ", 1796091139, "Optimus"], ["7Qo9n6pvD7kzgQNkF8j4Vh7k8RGnL9iuPA2yGBnAqS3P", 1796095248, "POKEMON"], ["Epsj2mgkBaojNaTDabzSqSy9sGn9wFcfaWbXJYNkYHTp", 1796099178, "FOMO"], ["EGeYfkxacnk6PYCrrNAkNTCMs7L7b84Nroxq8eFAcsec", 1796103127, "XTEN"], ["3AydaETKsZxCbYbBZeRLYhLL97RG9muiCHDabzfiozgE", 1796106942, "INFINITE"], ["2Aa3hoHjT2qAkfQ5A8MdurnwWGDiKsoD7e8D3xwnV3Ze", 1796111153, "GTA 6 Coin"], ["2Aa3hoHjT2qAkfQ5A8MdurnwWGDiKsoD7e8D3xwnV3Ze", 1796115227, "GTA 6 Coin"], ["yuDHZsExbHhiTuZaZ5mfSogrDr29fxZquQL8PZrzqSd", 1796119078, "AGORA"], ["yuDHZsExbHhiTuZaZ5mfSogrDr29fxZquQL8PZrzqSd", 1796123064, "AGORA"], ["4tm9bBHZQ6ZxhsYu8dQ45DCFqSw67eJpYuBpaJALJnBL", 1796127089, "XTEN"], ["yuDHZsExbHhiTuZaZ5mfSogrDr29fxZquQL8PZrzqSd", 1796131014, "AGORA"], ["8rnWM2V62b3GQzckAq3tXpKfGMWJ7E6MqKA5NEe9j45s", 1796134525, "BOPZOP"], ["DCSo6buZFzsezpnXmuA6CdHdbmcF4H6z9fkogWwwHPXo", 1796138468, "FIGHT"], ["zxTpi4BtaWX3mgdAPoezkMD1hxx8CdeCfrqXMWvSCLX", 1796142586, "STONK"], ["9FzFAT8M2PRk2Nn2rTNAMmdZSAwzBjbGTF8kH9xdraNk", 1796146506, "MONTRA"], ["CtAUQnSbPyJy4QNa4Z8vqcTJh3KLfu25KLaDNUQvvaaX", 1796150646, "MOTES"], ["CtAUQnSbPyJy4QNa4Z8vqcTJh3KLfu25KLaDNUQvvaaX", 1796154568, "MOTES"], ["HwcKsd6Rs5JQMw6GrLSY9eEntgBuUnsWARjpfpr8oqUW", 1796158391, "Grok AI"], ["6LmTscJBfNjDM1hLZdqGfHghYYS3UVak2kW84DwYQaFT", 1796162509, "HOOD"], ["6LmTscJBfNjDM1hLZdqGfHghYYS3UVak2kW84DwYQaFT", 1796166392, "HOOD"], ["6LmTscJBfNjDM1hLZdqGfHghYYS3UVak2kW84DwYQaFT", 1796170958, "HOOD"], ["Fe7bpDYCs74GqiCUF14HwgUMToPKV1d9mDYVX5BTohFr", 1796175029, "CLAUDIA"], ["Fe7bpDYCs74GqiCUF14HwgUMToPKV1d9mDYVX5BTohFr", 1796178966, "CLAUDIA"], ["A3FayDtGVswdFCZiooZkJ8zzavK143EWeANtMmjyg5Ei", 1796183033, "GTA6 Coin"], ["B6XCTBi1vDQuLqosbGe33oB9tpeojgKEiBqZjGYqo27C", 1796187376, "Flaset"], ["7dhYvRaj6fBS2upzmEhpdq49oguiwmsZ4pfnmvTUNsmB", 1796190711, "BUFFETTCOI"], ["7dhYvRaj6fBS2upzmEhpdq49oguiwmsZ4pfnmvTUNsmB", 1796194678, "BUFFETTCOI"], ["6sPC6JwTjfU9mD2K7bVYHxruao5gtP7ELk7yDFjNJur3", 1796198573, "CYBERCAB"], ["6sPC6JwTjfU9mD2K7bVYHxruao5gtP7ELk7yDFjNJur3", 1796202478, "CYBERCAB"], ["3CGQWR2cUvSir2Arkg19kdYVEFE9RubnxaYFR25CjPG2", 1796206310, "BUFFETT"], ["3CGQWR2cUvSir2Arkg19kdYVEFE9RubnxaYFR25CjPG2", 1796209573, "BUFFETT"], ["3CGQWR2cUvSir2Arkg19kdYVEFE9RubnxaYFR25CjPG2", 1796212852, "BUFFETT"]]
TP, SL, ROUND = 0.60, -0.20, 60

def candles(pool, t0):
    url = (f"https://api.geckoterminal.com/api/v2/networks/solana/pools/{pool}/ohlcv/minute"
           f"?aggregate=1&before_timestamp={t0 + (ROUND + 3) * 60}&limit={ROUND + 6}&currency=usd")
    for i in range(4):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "research-script"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return sorted(json.load(r)["data"]["attributes"]["ohlcv_list"])
        except Exception as e:
            print("retry", pool[:8], repr(e), flush=True); time.sleep(5 * (i + 1))
    return None

rows = []
for pool, t, sym in TRADES:
    c = candles(pool, t); time.sleep(2.2)
    c = [x for x in (c or []) if x[0] >= t - 60]
    if len(c) < 2:
        rows.append(dict(sym=sym, ok=False)); print(f"{sym:12s} no candles", flush=True); continue
    entry = c[0][4]  # close of the minute the bot bought in
    out = why = None
    for ts, o, h, l, cl, v in c[1:]:
        if l <= entry * (1 + SL):
            out, why = min(o, entry * (1 + SL)) / entry - 1, "sl"; break
        if h >= entry * (1 + TP):
            out, why = max(o, entry * (1 + TP)) / entry - 1, "tp"; break
        if ts - t >= ROUND * 60:
            out, why = cl / entry - 1, "round_end"; break
    if out is None:
        out, why = c[-1][4] / entry - 1, "short_series"
    rows.append(dict(sym=sym, ok=True, r=out, why=why))
    print(f"{sym:12s} {why:12s} {out*100:+7.1f} pct ({len(c)} candles)", flush=True)

ok = [x for x in rows if x["ok"]]
net = [150 * 0.988 * (1 + x["r"]) * 0.988 - 150 for x in ok]
print(f"\nRESULT trades with candles {len(ok)} of {len(rows)}; win {sum(n > 0 for n in net)/len(ok)*100:.0f} pct;"
      f" $150 a trade -> account ${150 + sum(net):.2f}")
print(f"median trade {statistics.median(x['r'] for x in ok)*100:+.1f} pct, mean {statistics.mean(x['r'] for x in ok)*100:+.1f} pct before costs")
for k in ("tp", "sl", "round_end", "short_series"):
    s = [x["r"] for x in ok if x["why"] == k]
    if s: print(f"  {k}: {len(s)} trades, mean {statistics.mean(s)*100:+.1f} pct")
half = len(ok) // 2
print(f"  first half ${sum(net[:half]):+.2f}, second half ${sum(net[half:]):+.2f}")
