"""Recorded replay: loop real detector output on the server for an always-on demo.

A recording is the per-second CSV written by `python -m cv.run --mode local`
(columns t, seat_id, person, belongings; other columns are ignored). It holds
only yes/no facts per seat, never images. When no laptop is sending for a
seat, the server plays its recording through the same state engine, labelled
"Replay". A laptop sending live or replay data always takes over.

Each loop plays the clip, holds the final facts for `hold` seconds so the end
state stays visible, then restarts. On restart the seat is reset to Available
(logged with reason "replay restart"), because a flagged seat would otherwise
wait for a staff release forever.
"""
from __future__ import annotations

import bisect
import csv
from pathlib import Path


class DemoReplay:
    def __init__(self, path: str | Path, now: float, time_scale: float = 60.0, hold: float = 30.0):
        self.path = Path(path)
        self.time_scale = time_scale
        self.start = now
        timelines: dict[str, list[tuple[float, bool, bool]]] = {}
        with self.path.open(newline="") as f:
            for r in csv.DictReader(f):
                timelines.setdefault(r["seat_id"], []).append(
                    (float(r["t"]), _bool(r["person"]), _bool(r["belongings"])))
        if not timelines:
            raise ValueError(f"{self.path} has no rows")
        self.seats = {sid: sorted(rows) for sid, rows in timelines.items()}
        self._times = {sid: [r[0] for r in rows] for sid, rows in self.seats.items()}
        self.length = max(rows[-1][0] for rows in self.seats.values()) + 1.0
        self.period = self.length + hold
        self._cycle: dict[str, int] = {}

    def facts(self, seat_id: str, now: float) -> tuple[bool, tuple[bool, bool]]:
        """(restarted since last call for this seat, (person, belongings))."""
        elapsed = max(0.0, now - self.start)
        cycle, pos = int(elapsed // self.period), elapsed % self.period
        restarted = seat_id in self._cycle and self._cycle[seat_id] != cycle
        self._cycle[seat_id] = cycle
        rows = self.seats[seat_id]
        i = bisect.bisect_right(self._times[seat_id], pos) - 1
        _, p, b = rows[max(i, 0)]  # past the end: hold the last facts
        return restarted, (p, b)


def _bool(v: str) -> bool:
    return str(v).strip().lower() in ("1", "true", "yes")
