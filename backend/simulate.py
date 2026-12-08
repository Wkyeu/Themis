"""Simulated filler seats so a demo map is not just four chairs.

Every seat driven here carries source="Simulated", and the UI shows that
label on the seat itself. Simulated seats are never presented as detected.
They run through the same SeatEngine as camera seats.
"""
import random

# phase -> (person, belongings)
FACTS = {
    "empty": (False, False),
    "seated": (True, True),
    "away_bag": (False, True),
}


class SimSeat:
    def __init__(self, rng: random.Random, now: float):
        self.rng = rng
        self.phase = rng.choice(["empty", "empty", "seated", "seated", "away_bag"])
        self.until = now + rng.uniform(5, 60)

    def facts(self, now: float):
        if now >= self.until:
            self._advance(now)
        return FACTS[self.phase]

    def _advance(self, now: float):
        r = self.rng.random()
        if self.phase == "empty":
            self.phase, dur = "seated", self.rng.uniform(40, 120)
        elif self.phase == "seated":
            if r < 0.6:
                self.phase, dur = "empty", self.rng.uniform(20, 80)
            else:
                self.phase, dur = "away_bag", self.rng.uniform(30, 90)
        else:  # away_bag: owner may come back; otherwise the bag waits for staff
            if r < 0.4:
                self.phase, dur = "seated", self.rng.uniform(30, 90)
            else:
                dur = 1e9
        self.until = now + dur

    def released(self, now: float):
        """Staff released the seat: the stand-in belongings are gone."""
        self.phase = "empty"
        self.until = now + self.rng.uniform(30, 90)


class Simulator:
    def __init__(self, seat_ids, now: float, seed: int = 7):
        rng = random.Random(seed)
        self.seats = {sid: SimSeat(rng, now) for sid in seat_ids}

        self.pinned: set[str] = set()   # seats a demo sample friend is sitting at
        # Demo only: one seat where someone has left a bag and walked off. It is flagged by the
        # normal engine rules and then waits for a (demo) staff member to check it.
        self.staged: str | None = None

    def facts(self, now: float):
        return {sid: (FACTS["seated"] if sid in self.pinned else s.facts(now)) for sid, s in self.seats.items()}

    def pin(self, seat_id: str) -> None:
        """A demo sample friend sits here: keep the seat occupied until unpinned."""
        if seat_id in self.seats:
            self.pinned.add(seat_id)

    def vacate(self, seat_id: str, now: float, leave_empty: float = 90.0) -> None:
        """Someone on the simulated floor packs up and leaves."""
        if seat_id in self.seats and seat_id not in self.pinned:
            s = self.seats[seat_id]
            s.phase, s.until = "empty", now + leave_empty

    def owner_returns(self, seat_id: str, now: float) -> None:
        """The simulated owner of a flagged seat comes back and sits down."""
        if seat_id in self.seats and seat_id not in self.pinned:
            s = self.seats[seat_id]
            s.phase, s.until = "seated", now + s.rng.uniform(40, 120)

    def unpin(self, seat_id: str, now: float, leave_empty: float = 90.0) -> None:
        """The sample friend left with their things: the seat stays empty for a while."""
        if seat_id in self.pinned:
            self.pinned.discard(seat_id)
            s = self.seats[seat_id]
            s.phase, s.until = "empty", now + leave_empty

    def stage(self, seat_id: str) -> None:
        """Demo: the person at this seat walks off and leaves their bag until staff check it."""
        if seat_id in self.seats and seat_id not in self.pinned:
            s = self.seats[seat_id]
            s.phase, s.until = "away_bag", float("inf")
            self.staged = seat_id

    def unstage(self, now: float, owner_back: bool = False) -> None:
        """Staff dealt with the staged seat (or the demo ended): back to normal simulation."""
        sid, self.staged = self.staged, None
        if sid and owner_back:
            self.owner_returns(sid, now)

    def released(self, seat_id: str, now: float):
        if seat_id == self.staged:
            self.staged = None
        if seat_id in self.seats:
            self.seats[seat_id].released(now)
