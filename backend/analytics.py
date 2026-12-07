"""Staff analytics, computed from the state log (no extra data is collected).

- utilisation: time-weighted share of each zone's seats that were In use, per time bucket
- flag outcomes: what happened to each "potentially unattended" episode, per zone
- KPIs: flags raised, checked by staff, median time to check, student reports

States persist between logged transitions. A seat with no transitions before the
window is treated as Available (the server starts every seat that way).
"""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict

from engine import AVAILABLE, OCCUPIED, UNATTENDED, VERIFYING

OUTCOMES = ("Owner returned", "Released by staff", "Confirmed in use", "Still open", "Demo reset")
NICE_BUCKETS = (60, 300, 900, 1800, 3600, 3 * 3600, 6 * 3600, 86400)


def pick_bucket(span_s: float, target_points: int = 48) -> int:
    for b in NICE_BUCKETS:
        if span_s / b <= target_points:
            return b
    return NICE_BUCKETS[-1]


def _outcome(old: str, new: str, reason: str) -> str:
    if reason == "replay restart":
        return "Demo reset"
    if old == VERIFYING and new == AVAILABLE:
        return "Released by staff"
    if old == VERIFYING and new == OCCUPIED and reason == "staff":
        return "Confirmed in use"
    return "Owner returned"  # back to occupied because a person was detected again


def compute(rows: list[dict], seats: dict[str, str], zones: list[dict], start: float, end: float) -> dict:
    """rows: state_log rows (any order). seats: seat_id -> zone id (seats to include)."""
    rows = sorted((r for r in rows if r["seat_id"] in seats and r["ts"] <= end), key=lambda r: (r["ts"], r["id"]))
    by_seat: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_seat[r["seat_id"]].append(r)

    span = max(end - start, 1.0)
    bucket = pick_bucket(span)
    first = start - (start % bucket)
    edges = []
    t = first
    while t < end:
        edges.append(t)
        t += bucket
    occ = {z["id"]: [0.0] * len(edges) for z in zones}
    zone_seats = Counter(seats.values())

    outcomes = {z["id"]: Counter() for z in zones}
    flags = staff_checked = reports = 0
    to_check: list[float] = []
    sources = Counter()

    for sid, zone in seats.items():
        state, since = AVAILABLE, None
        episode = None  # (start_ts, verified_ts)
        timeline = []   # (state, from, to) clipped later
        for r in by_seat.get(sid, []):
            ts = r["ts"]
            timeline.append((state, since, ts))
            if ts >= start:
                sources[r["source"]] += 1
            # flag episodes that start inside the window
            if r["new_state"] == UNATTENDED and r["old_state"] not in (UNATTENDED, VERIFYING):
                episode = [ts, None] if ts >= start else None
                if episode:
                    flags += 1
                    reports += r["reason"] == "report"
            elif episode and r["new_state"] == VERIFYING:
                episode[1] = ts
                staff_checked += 1
                to_check.append(ts - episode[0])
            elif episode and r["old_state"] in (UNATTENDED, VERIFYING) and r["new_state"] not in (UNATTENDED, VERIFYING):
                outcomes[zone][_outcome(r["old_state"], r["new_state"], r["reason"])] += 1
                episode = None
            state, since = r["new_state"], ts
        if episode:
            outcomes[zone]["Still open"] += 1
        timeline.append((state, since, end))

        # time-weighted occupancy per bucket
        for st, a, b in timeline:
            if st != OCCUPIED:
                continue
            a = start if a is None else max(a, start)
            b = min(b, end)
            if b <= a:
                continue
            i = int((a - first) // bucket)
            while a < b and i < len(edges):
                seg_end = min(b, edges[i] + bucket)
                occ[zone][i] += seg_end - a
                a = seg_end
                i += 1

    util = {}
    for z in zones:
        n = zone_seats.get(z["id"], 0)
        if not n:
            continue
        vals = []
        for i, e in enumerate(edges):
            lo, hi = max(e, start), min(e + bucket, end)
            dur = (hi - lo) * n
            vals.append(round(100 * occ[z["id"]][i] / dur, 1) if dur > 0 else None)
        util[z["id"]] = vals

    all_vals = [v for vs in util.values() for v in vs if v is not None]
    return {
        "range": {"start": start, "end": end},
        "bucket_s": bucket,
        "zones": [{"id": z["id"], "name": z["name"], "seats": zone_seats.get(z["id"], 0)}
                  for z in zones if zone_seats.get(z["id"])],
        "sources": dict(sources),
        "kpis": {
            "flags": flags,
            "staff_checked": staff_checked,
            "median_check_s": round(statistics.median(to_check), 1) if to_check else None,
            "reports": reports,
            "avg_utilisation": round(sum(all_vals) / len(all_vals), 1) if all_vals else None,
        },
        "utilisation": {"t": [max(e, start) for e in edges], "series": util},
        "outcomes": {"order": list(OUTCOMES),
                     "by_zone": {z: {o: c.get(o, 0) for o in OUTCOMES} for z, c in outcomes.items() if z in util}},
    }
