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

    def facts(self, now: float):
        return {sid: s.facts(now) for sid, s in self.seats.items()}

    def released(self, seat_id: str, now: float):
        if seat_id in self.seats:
            self.seats[seat_id].released(now)
