"""Staff analytics assistant: answers questions about library occupancy
using the ILMUcode API and pre-built queries over the state log.

The model never sees raw SQL and never writes any. It picks one of the
query tools below (plain Python functions over the same rows the
analytics charts use), the backend executes it, and the model explains
the returned numbers. Only aggregate counts leave the server; the log
itself holds booleans, no personal data.
"""
from __future__ import annotations

import json
import logging
import os
from collections import Counter, defaultdict
from datetime import datetime, timezone

import httpx

from engine import AVAILABLE, OCCUPIED, UNATTENDED, VERIFYING

log = logging.getLogger("uvicorn.error")

BASE_URL = os.environ.get("THEMIS_LLM_BASE_URL", "https://api.ilmu.ai/v1")
API_KEY = os.environ.get("THEMIS_LLM_API_KEY")
MODEL = os.environ.get("THEMIS_LLM_MODEL", "ilmu-glm-5.3")
MAX_ROUNDS = 4
TIMEOUT_S = 60.0

SYSTEM_PROMPT = """You are the analytics assistant inside Themis, a library seat-monitoring system.
Staff ask you questions about seat occupancy, seat-hogging flags and staff response times.
Answer only from the tool results: cite the numbers you were given, and say what each tool
returned so staff can check it against the charts. If a question needs data the tools don't
cover, say that plainly instead of guessing. If no tool fits, or the results are empty, say so.
Keep answers short (a few sentences, or a short list). Aggregate counts only; there is no
person-level data to reveal. Times in the tool results are UTC unix seconds unless stated."""


class _Ctx:
    """Rows, seats and zones captured per request, shared by all tools."""

    def __init__(self, rows: list[dict], seats: dict[str, str], zones: list[dict], now: float):
        self.rows = sorted(rows, key=lambda r: (r["ts"], r["id"]))
        self.seats = seats          # seat_id -> zone id
        self.zones = zones          # [{"id", "name"}]
        self.zone_names = {z["id"]: z["name"] for z in zones}
        self.now = now


def _window(ctx: _Ctx, hours: float) -> tuple[float, float]:
    if hours <= 0:
        start = min((r["ts"] for r in ctx.rows), default=ctx.now - 3600)
    else:
        start = ctx.now - hours * 3600
    return start, ctx.now


def _fmt_time(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _zoned(ctx: _Ctx, counts: dict) -> list[dict]:
    return [{"zone": ctx.zone_names.get(z, z), **{k: v for k, v in c.items() if k != "zone"}} for z, c in counts.items()]


def _flag_outcomes(ctx: _Ctx, hours: float) -> dict:
    """What happened to every "unattended?" flag episode, per zone."""
    start, end = _window(ctx, hours)
    outcomes = defaultdict(Counter)
    episode = None  # (seat, zone, start_ts, verified_ts)
    for r in ctx.rows:
        sid = r["seat_id"]
        if r["ts"] < start or sid not in ctx.seats:
            continue
        zone = ctx.seats[sid]
        if r["new_state"] == UNATTENDED and r["old_state"] not in (UNATTENDED, VERIFYING):
            episode = (sid, zone, r["ts"], None)
        elif episode and r["new_state"] == VERIFYING:
            episode = (episode[0], episode[1], episode[2], r["ts"])
        elif episode and r["old_state"] in (UNATTENDED, VERIFYING) and r["new_state"] not in (UNATTENDED, VERIFYING):
            o = ("Demo reset" if r["reason"] == "replay restart"
                 else "Released by staff" if r["old_state"] == VERIFYING and r["new_state"] == AVAILABLE
                 else "Confirmed in use" if r["old_state"] == VERIFYING and r["new_state"] == OCCUPIED
                 else "Owner returned")
            outcomes[zone][o] += 1
            episode = None
    if episode:
        outcomes[episode[1]]["Still open"] += 1
    return {
        "window": {"from": _fmt_time(start), "to": _fmt_time(end)},
        "by_zone": _zoned(ctx, dict(outcomes)),
        "legend": {
            "Confirmed in use": "staff checked and the owner was back",
            "Released by staff": "staff released the seat to Free",
            "Owner returned": "person detected again before staff acted",
            "Still open": "flag never resolved",
            "Demo reset": "replay restart",
        },
    }


def _unattended_by_hour(ctx: _Ctx, hours: float) -> dict:
    """When seat-hogging flags are raised, bucketed by hour of day (UTC)."""
    start, end = _window(ctx, hours)
    hours_c = Counter()
    for r in ctx.rows:
        if (r["ts"] >= start and r["ts"] <= end and r["new_state"] == UNATTENDED
                and r["old_state"] not in (UNATTENDED, VERIFYING) and r["seat_id"] in ctx.seats):
            h = datetime.fromtimestamp(r["ts"], tz=timezone.utc).hour
            hours_c[h] += 1
    return {
        "window": {"from": _fmt_time(start), "to": _fmt_time(end)},
        "flags_by_hour_utc": {f"{h:02d}:00": n for h, n in sorted(hours_c.items())},
        "total_flags": sum(hours_c.values()),
    }


def _check_delays(ctx: _Ctx, hours: float) -> dict:
    """How quickly staff picked up flags: flag raised -> staff 'verify'."""
    start, end = _window(ctx, hours)
    episode_start = None
    delays, flagged_unchecked = [], 0
    for r in ctx.rows:
        sid = r["seat_id"]
        if r["ts"] < start or sid not in ctx.seats:
            continue
        if r["new_state"] == UNATTENDED and r["old_state"] not in (UNATTENDED, VERIFYING):
            episode_start = r["ts"]
        elif episode_start is not None:
            if r["new_state"] == VERIFYING:
                delays.append(r["ts"] - episode_start)
                episode_start = None
            elif r["new_state"] not in (UNATTENDED, VERIFYING) and r["old_state"] == UNATTENDED:
                flagged_unchecked += 1  # resolved without staff ever verifying
                episode_start = None
    delays.sort()
    med = delays[len(delays) // 2] if delays else None
    return {
        "window": {"from": _fmt_time(start), "to": _fmt_time(end)},
        "flags_picked_up": len(delays),
        "resolved_without_staff": flagged_unchecked,
        "median_response_s": round(med, 1) if med is not None else None,
        "slowest_response_s": round(delays[-1], 1) if delays else None,
    }


def _utilisation(ctx: _Ctx, hours: float, bucket: float) -> dict:
    """Time-weighted share of seats In use, per zone, using the same code as the chart."""
    from . import analytics  # late import keeps module import order simple in tests
    start, end = _window(ctx, hours)
    out = analytics.compute(ctx.rows, ctx.seats, ctx.zones, start, end)
    return {
        "window": {"from": _fmt_time(start), "to": _fmt_time(end)},
        "avg_utilisation_pct": out["kpis"]["avg_utilisation"],
        "bucket_s": out["bucket_s"],
        "per_zone": {z["name"]: out["utilisation"]["series"][z["id"]]
                     for z in out["zones"] if z["id"] in out["utilisation"]["series"]},
        "util_times": out["utilisation"]["t"],
        "zone_seat_counts": {z["name"]: z["seats"] for z in out["zones"]},
    }


def _recent_changes(ctx: _Ctx, limit: int) -> dict:
    rows = ctx.rows[-limit:]
    return {
        "count": len(rows),
        "changes": [{"time": _fmt_time(r["ts"]), "seat": r["seat_id"],
                     "zone": ctx.zone_names.get(ctx.seats.get(r["seat_id"], ""), r["seat_id"]),
                     "from": r["old_state"], "to": r["new_state"], "reason": r["reason"], "source": r["source"]}
                    for r in rows],
    }


def _current_state(ctx: _Ctx) -> dict:
    state: dict[str, str] = {}
    for r in ctx.rows:
        if r["seat_id"] in ctx.seats:
            state[r["seat_id"]] = r["new_state"]
    c = Counter((ctx.seats[s], st) for s, st in state.items() if s in ctx.seats)
    by_zone = defaultdict(dict)
    for (zone, st), n in c.items():
        by_zone[zone][st] = n
    return {
        "now": _fmt_time(ctx.now),
        "by_zone": _zoned(ctx, dict(by_zone)),
        "legend": {"available": "Free", "occupied": "In use",
                   "potentially_unattended": "Unattended? (flagged)",
                   "under_verification": "Staff checking"},
    }


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "flag_outcomes_by_zone",
            "description": "How many 'unattended?' (seat hogging) flags each floor/zone got, and what happened "
                           "to them: confirmed in use, released by staff, owner returned, still open. "
                           "Use for questions about where or how often seat hogging happens.",
            "parameters": {"type": "object", "properties": {
                "hours": {"type": "number", "description": "time window in hours; 0 = all logged history",
                          "default": 24}},
                "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "unattended_by_hour",
            "description": "Count of 'unattended?' flags by hour of day (UTC). Use for questions about "
                           "what time of day seat hogging is worst.",
            "parameters": {"type": "object", "properties": {
                "hours": {"type": "number", "description": "time window in hours; 0 = all logged history",
                          "default": 168}},
                "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "staff_response_times",
            "description": "How quickly staff picked up flagged seats (flag raised to staff verify), "
                           "median and slowest, plus how many flags were never picked up. "
                           "Use for questions about staff response performance.",
            "parameters": {"type": "object", "properties": {
                "hours": {"type": "number", "description": "time window in hours; 0 = all logged history",
                          "default": 24}},
                "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "utilisation_by_zone",
            "description": "Time-weighted percentage of seats in use per floor/zone over time, same numbers "
                           "as the 'Seats in use over time' chart. Use for occupancy/utilisation questions "
                           "and trends over a day or week.",
            "parameters": {"type": "object", "properties": {
                "hours": {"type": "number", "description": "time window in hours; 0 = all logged history",
                          "default": 24}},
                "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "current_seat_states",
            "description": "Seat state counts (free / in use / unattended? / staff checking) per floor/zone "
                           "right now, from the log. Use for 'how many seats are X right now' questions.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recent_state_changes",
            "description": "The last few state changes with time, seat, zone, reason and source. "
                           "Use for 'what happened recently' questions.",
            "parameters": {"type": "object", "properties": {
                "limit": {"type": "integer", "description": "how many changes to return", "default": 20,
                          "minimum": 1, "maximum": 100}},
                "required": []},
        },
    },
]

_FN = {
    "flag_outcomes_by_zone": lambda ctx, hours=24: _flag_outcomes(ctx, hours),
    "unattended_by_hour": lambda ctx, hours=168: _unattended_by_hour(ctx, hours),
    "staff_response_times": lambda ctx, hours=24: _check_delays(ctx, hours),
    "utilisation_by_zone": lambda ctx, hours=24: _utilisation(ctx, hours, 3600),
    "current_seat_states": lambda ctx: _current_state(ctx),
    "recent_state_changes": lambda ctx, limit=20: _recent_changes(ctx, limit),
}


def configured() -> bool:
    return bool(API_KEY)


def answer(rows: list[dict], seats: dict[str, str], zones: list[dict], now: float,
           question: str) -> dict:
    """Run the tool-calling loop. Returns {answer, tool_calls, ok, error?}."""
    if not configured():
        return {"ok": False, "error": "no API key", "answer": None,
                "detail": "Set THEMIS_LLM_API_KEY on the server to enable the assistant."}
    ctx = _Ctx(rows, seats, zones, now)
    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": question},
    ]
    calls = []
    for _ in range(MAX_ROUNDS):
        resp = _chat(messages)
        msg = resp["choices"][0]["message"]
        tool_reqs = msg.get("tool_calls") or []
        if not tool_reqs:
            return {"ok": True, "answer": msg.get("content", ""), "tool_calls": calls}
        messages.append(msg)
        for req in tool_reqs:
            name = req["function"]["name"]
            args = json.loads(req["function"]["arguments"] or "{}")
            calls.append({"name": name, "args": args})
            try:
                result = _FN[name](ctx, **args)
            except Exception as e:  # bad args from the model: report, don't crash
                result = {"error": f"tool failed: {e}"}
            messages.append({
                "role": "tool",
                "tool_call_id": req["id"],
                "content": json.dumps(result, default=str),
            })
    return {"ok": False, "error": "no final answer",
            "answer": "The assistant kept requesting data without answering. Try rephrasing.",
            "tool_calls": calls}


def _chat(messages: list[dict]) -> dict:
    r = httpx.post(
        f"{BASE_URL}/chat/completions",
        headers={"Authorization": f"Bearer {API_KEY}"},
        json={"model": MODEL, "messages": messages, "tools": TOOLS, "temperature": 0.2},
        timeout=TIMEOUT_S,
    )
    r.raise_for_status()
    return r.json()
