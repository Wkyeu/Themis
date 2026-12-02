from eval.score import score_seat

FLAG = "potentially_unattended"


def test_perfect_run():
    segs = [(0, 10, "available"), (10, 20, "occupied"), (20, 30, FLAG)]
    samples = [(t, "available" if t < 10 else "occupied" if t < 20 else FLAG) for t in range(30)]
    hit, total, wrong, missed, flags = score_seat(segs, samples, tol=2)
    assert hit == total and wrong == 0 and missed == 0 and flags == 1


def test_wrong_and_missed_flags_counted():
    segs = [(0, 10, "occupied"), (10, 20, FLAG)]
    samples = [(t, FLAG if 3 <= t < 6 else "occupied") for t in range(20)]
    _, _, wrong, missed, _ = score_seat(segs, samples, tol=2)
    assert wrong == 1 and missed == 1
