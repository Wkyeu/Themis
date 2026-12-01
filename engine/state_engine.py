"""Four-state seat engine. The only code that changes a seat's state.

Inputs per tick: two smoothed facts (person present, belongings present) and
the current time. Staff actions and student reports come in through
`action()`. The engine never reads the wall clock, so it is deterministic and
testable with fake sequences.

States
  available               nobody and nothing on the seat
  occupied                a person is using it (or recently was, with their things)
  potentially_unattended  belongings, no person, for T_away: a flag for staff, never a verdict
  under_verification      a staff member has picked up the flag

Transitions (spec table, plus one addition marked *)
  available  -> occupied                person present continuously for T_sit
  available  -> potentially_unattended  * belongings, no person, for T_away
                                          (a bag dropped to save a seat without sitting)
  occupied   -> potentially_unattended  no person for T_away while belongings remain
  occupied   -> available               no person and no belongings for T_clear
  potentially_unattended -> occupied    person present again for T_sit (owner returned)
  potentially_unattended -> under_verification   staff "verify"
  under_verification -> available       staff "release"
  under_verification -> occupied        staff "confirm", or person present for T_sit
  available / occupied -> potentially_unattended  student "report", only while no person is detected
"""
from __future__ import annotations

from dataclasses import dataclass, field

AVAILABLE = "available"
OCCUPIED = "occupied"
UNATTENDED = "potentially_unattended"
VERIFYING = "under_verification"
STATES = (AVAILABLE, OCCUPIED, UNATTENDED, VERIFYING)

REASON_DETECTOR = "detector"
REASON_TIMER = "timer"
REASON_STAFF = "staff"
REASON_REPORT = "report"


@dataclass
class EngineConfig:
    t_sit: float = 10.0        # seconds, real time
    t_away: float = 20 * 60.0
    t_clear: float = 2 * 60.0
    time_scale: float = 1.0    # 60 => 20 min plays as 20 s

    def scaled(self, seconds: float) -> float:
        return seconds / max(self.time_scale, 1e-9)

    @property
    def sit(self) -> float:
        return self.scaled(self.t_sit)

    @property
    def away(self) -> float:
        return self.scaled(self.t_away)

    @property
    def clear(self) -> float:
        return self.scaled(self.t_clear)


@dataclass
class Transition:
    seat_id: str
    old: str
    new: str
    t: float
    reason: str


@dataclass
class SeatEngine:
    seat_id: str
    config: EngineConfig = field(default_factory=EngineConfig)
    state: str = AVAILABLE
    state_since: float = 0.0
    person: bool = False
    belongings: bool = False
    # when the current run of each condition began (None = not currently true)
    person_since: float | None = None
    absent_since: float | None = None
    empty_since: float | None = None
    left_items_since: float | None = None  # no person AND belongings

    def __post_init__(self):
        self._started = False

    # ---- detector input -------------------------------------------------
    def step(self, now: float, person: bool, belongings: bool) -> Transition | None:
        if not self._started:
            self._started = True
            self.state_since = now
        self.person, self.belongings = bool(person), bool(belongings)
        self._track(now)
        return self._evaluate(now)

    def _track(self, now: float) -> None:
        p, b = self.person, self.belongings
        self.person_since = (self.person_since if self.person_since is not None else now) if p else None
        self.absent_since = None if p else (self.absent_since if self.absent_since is not None else now)
        empty = not p and not b
        self.empty_since = (self.empty_since if self.empty_since is not None else now) if empty else None
        left = not p and b
        self.left_items_since = (self.left_items_since if self.left_items_since is not None else now) if left else None

    def _held(self, since: float | None, now: float, duration: float) -> bool:
        return since is not None and now - since >= duration - 1e-9  # float tolerance

    def _evaluate(self, now: float) -> Transition | None:
        c = self.config
        s = self.state
        if s == AVAILABLE:
            if self._held(self.person_since, now, c.sit):
                return self._go(OCCUPIED, now, REASON_DETECTOR)
            if self._held(self.left_items_since, now, c.away):
                return self._go(UNATTENDED, now, REASON_TIMER)
        elif s == OCCUPIED:
            if self._held(self.empty_since, now, c.clear):
                return self._go(AVAILABLE, now, REASON_TIMER)
            if self.belongings and self._held(self.absent_since, now, c.away):
                return self._go(UNATTENDED, now, REASON_TIMER)
        elif s in (UNATTENDED, VERIFYING):
            if self._held(self.person_since, now, c.sit):
                return self._go(OCCUPIED, now, REASON_DETECTOR)
        return None

    # ---- staff / student input -------------------------------------------
    def action(self, now: float, action: str) -> Transition:
        """Apply 'verify', 'release', 'confirm' (staff) or 'report' (student).

        Raises ValueError if the action is not valid in the current state.
        """
        s = self.state
        if action == "verify" and s == UNATTENDED:
            return self._go(VERIFYING, now, REASON_STAFF)
        if action == "release" and s == VERIFYING:
            return self._go(AVAILABLE, now, REASON_STAFF)
        if action == "confirm" and s == VERIFYING:
            return self._go(OCCUPIED, now, REASON_STAFF)
        if action == "report" and s in (AVAILABLE, OCCUPIED) and not self.person:
            return self._go(UNATTENDED, now, REASON_REPORT)
        raise ValueError(f"'{action}' is not allowed while seat {self.seat_id} is {s}"
                         + (" and a person is detected" if action == "report" and self.person else ""))

    # ---- helpers ----------------------------------------------------------
    def _go(self, new: str, now: float, reason: str) -> Transition:
        t = Transition(self.seat_id, self.state, new, now, reason)
        self.state = new
        self.state_since = now
        # Restart every timer from the moment of the transition, so a staff
        # "confirm" on an empty seat does not instantly re-flag from an old
        # absence, and a released seat starts its clocks fresh.
        if self.person_since is not None:
            self.person_since = now
        if self.absent_since is not None:
            self.absent_since = now
        if self.empty_since is not None:
            self.empty_since = now
        if self.left_items_since is not None:
            self.left_items_since = now
        return t

    def time_in_state(self, now: float) -> float:
        return max(0.0, now - self.state_since)
