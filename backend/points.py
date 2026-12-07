"""Study points, streaks and friends-only leaderboards.

How time is counted (per QR check-in, keyed by anonymous device ID):
- Checked in and the seat is In use (or Free during the short check-in grace)
  -> counts as study time.
- Seat flagged Unattended? or Staff checking -> time is held as *pending*:
    - staff confirm in use, or the owner comes back -> pending time is credited
    - staff release the seat -> pending time is lost and the check-in ends
- Camera feed offline -> nothing counts.
Time follows the seat's time_scale, so a x60 replay demo also earns x60.

Points: 1 point per 5 minutes studied (no daily cap). A day with at least
30 minutes keeps your streak; each streak day earns a bonus of
2 x (streak length so far, up to 7) points.

Days and weeks use local library time (UTC+8 by default; weeks start Monday).
Only per-device daily totals are stored: no seats, no times of day.
"""
from __future__ import annotations

import sqlite3
import threading
from datetime import date, datetime, timedelta, timezone

POINT_SECONDS = 300
STREAK_SECONDS = 1800
STREAK_BONUS = 2
STREAK_BONUS_MAX_DAYS = 7

SCHEMA = """
CREATE TABLE IF NOT EXISTS study (
    device  TEXT NOT NULL,
    day     TEXT NOT NULL,
    seconds REAL NOT NULL,
    PRIMARY KEY (device, day)
);
"""


class Points:
    def __init__(self, path: str, tz_hours: float = 8.0, flush_every: float = 15.0):
        self.tz = timezone(timedelta(hours=tz_hours))
        self.flush_every = flush_every
        self._lock = threading.Lock()
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(SCHEMA)
        self._buffer: dict[tuple[str, str], float] = {}   # (device, day) -> seconds not yet written
        self.pending: dict[str, tuple[str, float]] = {}     # seat -> (device, seconds) while flagged
        self._last_flush = 0.0

    # ---- time ----------------------------------------------------------------------------
    def day_of(self, ts: float) -> date:
        return datetime.fromtimestamp(ts, self.tz).date()

    def add(self, device: str, seconds: float, now: float) -> None:
        if seconds <= 0:
            return
        k = (device, self.day_of(now).isoformat())
        self._buffer[k] = self._buffer.get(k, 0.0) + seconds
        if now - self._last_flush >= self.flush_every:
            self.flush(now)

    def flush(self, now: float = 0.0) -> None:
        with self._lock:
            for (dev, day), sec in self._buffer.items():
                self._db.execute(
                    "INSERT INTO study (device, day, seconds) VALUES (?,?,?) "
                    "ON CONFLICT(device, day) DO UPDATE SET seconds = seconds + excluded.seconds", (dev, day, sec))
            self._db.commit()
        self._buffer.clear()
        self._last_flush = now

    # ---- per tick: called by the hub for every checked-in seat ----------------------------------
    def accrue(self, device: str, seat: str, state: str, stale: bool, seconds: float, now: float) -> None:
        if stale or seconds <= 0:
            return
        if state in ("potentially_unattended", "under_verification"):
            dev, held = self.pending.get(seat, (device, 0.0))
            self.pending[seat] = (device, (held if dev == device else 0.0) + seconds)
        elif state in ("occupied", "available"):
            self.add(device, seconds, now)

    def credit(self, seat: str, now: float) -> None:
        """Staff confirmed in use, or the owner returned: flagged time counts after all."""
        dev, held = self.pending.pop(seat, (None, 0.0))
        if dev:
            self.add(dev, held, now)

    def forfeit(self, seat: str) -> None:
        """Staff released the seat: the flagged time never counts."""
        self.pending.pop(seat, None)

    # ---- reading -------------------------------------------------------------------------------------
    def days(self, devices: list[str], since: date) -> dict[str, dict[date, float]]:
        self.flush(self._last_flush)
        out: dict[str, dict[date, float]] = {d: {} for d in devices}
        if not devices:
            return out
        q = f"SELECT device, day, seconds FROM study WHERE day >= ? AND device IN ({','.join('?' * len(devices))})"
        with self._lock:
            for dev, day, sec in self._db.execute(q, [since.isoformat(), *devices]):
                out[dev][date.fromisoformat(day)] = sec
        return out

    @staticmethod
    def day_points(seconds: float) -> int:
        return int(seconds // POINT_SECONDS)

    @staticmethod
    def score(history: dict[date, float], start: date, end: date) -> dict:
        """Points, minutes and streak for the days start..end inclusive (history must reach back far enough)."""
        streak_at: dict[date, int] = {}
        d, run = min(history, default=start), 0
        while d <= end:
            run = run + 1 if history.get(d, 0) >= STREAK_SECONDS else 0
            streak_at[d] = run
            d += timedelta(days=1)
        pts = mins = 0
        d = start
        while d <= end:
            sec = history.get(d, 0.0)
            mins += sec / 60
            pts += Points.day_points(sec)
            if streak_at.get(d):
                pts += STREAK_BONUS * min(streak_at[d], STREAK_BONUS_MAX_DAYS)
            d += timedelta(days=1)
        today_streak = streak_at.get(end, 0) or streak_at.get(end - timedelta(days=1), 0)
        return {"points": pts, "minutes": round(mins), "streak": today_streak}
