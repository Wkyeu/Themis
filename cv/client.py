"""Tiny stdlib HTTP client for /api/ingest. Sends per-seat booleans only."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request


def post(api: str, token: str, payload: dict) -> dict | None:
    req = urllib.request.Request(
        api.rstrip("/") + "/api/ingest", data=json.dumps(payload).encode(), method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=3) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        print(f"[ingest] HTTP {e.code}: {e.read().decode(errors='replace')[:200]}", file=sys.stderr)
    except Exception as e:  # network hiccup: keep going, try again next tick
        print(f"[ingest] failed: {e}", file=sys.stderr)
    return None
