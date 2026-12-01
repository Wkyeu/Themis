"""State engine unit tests on fake detection sequences (no video)."""
import pytest

from engine import (
    AVAILABLE, OCCUPIED, UNATTENDED, VERIFYING,
    EngineConfig, SeatEngine, Smoother,
)

FPS = 10
DT = 1 / FPS


class Pipe:
    """Smoother x2 + engine, fed per-frame raw detections like the detector does."""

    def __init__(self, time_scale=1.0, window=2.0):
        self.cfg = EngineConfig(time_scale=time_scale)
        self.eng = SeatEngine("S1", self.cfg)
        self.sp = Smoother(window)
        self.sb = Smoother(window)
        self.t = 0.0
        self.log = []

    def frame(self, person, belongings):
        p = self.sp.update(self.t, person)
        b = self.sb.update(self.t, belongings)
        tr = self.eng.step(self.t, p, b)
        if tr:
            self.log.append(tr)
        self.t = round(self.t + DT, 6)

    def run(self, seconds, person, belongings):
        for _ in range(int(round(seconds * FPS))):
            self.frame(person, belongings)

    @property
    def state(self):
        return self.eng.state


def seated(pipe, seconds=15, belongings=True):
    pipe.run(seconds, True, belongings)
    assert pipe.state == OCCUPIED


# ---- 1. smoothing --------------------------------------------------------

def test_single_missed_frame_does_not_change_state():
    p = Pipe()
    seated(p)
    before = len(p.log)
    p.frame(False, False)  # one dropped detection
    p.run(5, True, True)
    assert p.state == OCCUPIED
    assert len(p.log) == before


def test_smoother_majority_and_tie_keeps_previous():
    s = Smoother(window_s=1.0)
    assert s.update(0.0, True) is True
    assert s.update(0.1, False) is True  # 1-1 tie -> keep previous
    assert s.update(0.2, False) is False  # 1-2 -> False


def test_single_false_positive_person_does_not_occupy():
    p = Pipe()
    p.run(5, False, False)
    p.frame(True, False)
    p.run(20, False, False)
    assert p.state == AVAILABLE


# ---- 2. timers fire just after the threshold, not just before -------------

def _engine(**kw):
    return SeatEngine("S1", EngineConfig(**kw))


def test_t_sit_threshold():
    e = _engine()
    e.step(0.0, True, False)
    assert e.step(9.9, True, False) is None
    assert e.state == AVAILABLE
    tr = e.step(10.0, True, False)
    assert tr and tr.new == OCCUPIED and tr.reason == "detector"


def test_t_away_threshold():
    e = _engine()
    e.step(0, True, True); e.step(10, True, True)
    assert e.state == OCCUPIED
    e.step(100, False, True)                 # person leaves, bag stays
    e.step(100 + 1199.9, False, True)
    assert e.state == OCCUPIED
    tr = e.step(100 + 1200.0, False, True)
    assert tr and tr.new == UNATTENDED and tr.reason == "timer"


def test_t_clear_threshold():
    e = _engine()
    e.step(0, True, True); e.step(10, True, True)
    e.step(50, False, False)                 # left with their things
    e.step(50 + 119.9, False, False)
    assert e.state == OCCUPIED
    tr = e.step(50 + 120.0, False, False)
    assert tr and tr.new == AVAILABLE


def test_leaving_without_belongings_is_never_flagged():
    p = Pipe(time_scale=60)
    seated(p)
    p.run(60, False, False)
    assert p.state == AVAILABLE
    assert all(tr.new != UNATTENDED for tr in p.log)


def test_bag_dropped_on_available_seat_is_flagged_after_t_away():
    e = _engine()
    e.step(0, False, True)
    assert e.step(1199.9, False, True) is None
    assert e.step(1200, False, True).new == UNATTENDED


# ---- 3. returning person -------------------------------------------------

def test_return_moves_unattended_back_to_occupied():
    p = Pipe(time_scale=60)
    seated(p)
    p.run(25, False, True)                   # 20 s scaled = 20 min
    assert p.state == UNATTENDED
    p.run(3, True, True)
    assert p.state == OCCUPIED
    assert p.log[-1].reason == "detector"


def test_person_sitting_still_with_laptop_stays_occupied():
    p = Pipe(time_scale=60)
    seated(p)
    # head down: detector misses the person in roughly 1 of every 4 frames
    for i in range(600):
        p.frame(i % 4 != 0, True)
    assert p.state == OCCUPIED


# ---- 4. staff actions ------------------------------------------------------

def _flagged():
    e = _engine(time_scale=60)
    e.step(0, True, True); e.step(1, True, True)
    e.step(2, False, True); e.step(30, False, True)
    assert e.state == UNATTENDED
    return e


def test_staff_verify_then_release():
    e = _flagged()
    assert e.action(31, "verify").new == VERIFYING
    tr = e.action(40, "release")
    assert tr.new == AVAILABLE and tr.reason == "staff"


def test_staff_confirm_moves_to_occupied_and_does_not_instantly_reflag():
    e = _flagged()
    e.action(31, "verify")
    assert e.action(32, "confirm").new == OCCUPIED
    assert e.step(33, False, True) is None   # timers restarted at confirm
    assert e.state == OCCUPIED


def test_person_detected_during_verification_moves_to_occupied():
    e = _flagged()
    e.action(31, "verify")
    e.step(32, True, True)
    assert e.step(32 + e.config.sit, True, True).new == OCCUPIED


def test_invalid_actions_raise():
    e = _engine()
    with pytest.raises(ValueError):
        e.action(0, "release")
    with pytest.raises(ValueError):
        e.action(0, "verify")


def test_flagged_seat_only_returns_to_available_via_staff():
    e = _flagged()
    e.step(40, False, False)                 # bag removed by someone
    e.step(400, False, False)
    assert e.state == UNATTENDED


def test_report_only_when_no_person_detected():
    e = _engine()
    e.step(0, True, True); e.step(10, True, True)
    with pytest.raises(ValueError):
        e.action(11, "report")
    e.step(12, False, True)
    assert e.action(13, "report").new == UNATTENDED


# ---- 5. time_scale compresses all timers consistently --------------------

@pytest.mark.parametrize("scale", [1, 60])
def test_time_scale_compresses_all_timers(scale):
    cfg = EngineConfig(time_scale=scale)
    for name, base in (("sit", 10), ("away", 1200), ("clear", 120)):
        assert getattr(cfg, name) == pytest.approx(base / scale)

    e = SeatEngine("S1", cfg)
    e.step(0, True, True)
    assert e.step(cfg.sit - 0.01, True, True) is None
    assert e.step(cfg.sit, True, True).new == OCCUPIED
    t0 = cfg.sit + 1
    e.step(t0, False, True)
    assert e.step(t0 + cfg.away - 0.01, False, True) is None
    assert e.step(t0 + cfg.away, False, True).new == UNATTENDED
