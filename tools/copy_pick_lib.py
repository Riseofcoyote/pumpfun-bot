"""Shared GeckoTerminal GET with free-tier pacing (read-only)."""
import json
import time
import urllib.error
import urllib.request


def get(url):
    for attempt in range(6):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "curl/8.5.0", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                out = json.loads(r.read())
            time.sleep(2.2)
            return out
        except urllib.error.HTTPError as e:
            print(f"  {e.code} on {url[:90]} retry {attempt + 1}")
            time.sleep(15 * (attempt + 1))
        except Exception as e:  # noqa: BLE001
            print(f"  {type(e).__name__} on {url[:90]} retry {attempt + 1}")
            time.sleep(10)
    return None
