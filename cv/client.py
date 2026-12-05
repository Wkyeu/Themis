"""Tiny stdlib HTTP client for /api/ingest. Sends per-seat booleans only."""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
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


def post_frame(api: str, token: str, zone: str, jpeg: bytes, source: str = "Live") -> bool:
    """Send one JPEG to the staff-only camera panel (server keeps it in memory only)."""
    req = urllib.request.Request(
        api.rstrip("/") + "/api/ingest/frame?" + urllib.parse.urlencode({"zone": zone, "source": source}), data=jpeg, method="POST",
        headers={"Content-Type": "image/jpeg", "Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(req, timeout=5):
            return True
    except Exception as e:
        print(f"[frame] failed: {e}", file=sys.stderr)
        return False
