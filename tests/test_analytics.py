from backend.analytics import compute, pick_bucket

ZONES = [{"id": "z", "name": "Zone"}]


def row(i, seat, old, new, ts, reason="detector", source="Replay"):
    return {"id": i, "seat_id": seat, "old_state": old, "new_state": new, "ts": ts, "reason": reason, "source": source}


def test_utilisation_is_time_weighted_per_zone():
    # 2 seats; A occupied for the first half of a 1 h window, B never
    rows = [row(1, "A", "available", "occupied", 0), row(2, "A", "occupied", "available", 1800)]
    out = compute(rows, {"A": "z", "B": "z"}, ZONES, 0, 3600)
    assert out["bucket_s"] == pick_bucket(3600)
    assert out["kpis"]["avg_utilisation"] == 25.0          # 1 of 2 seats, half the time
    assert max(out["utilisation"]["series"]["z"]) == 50.0


def test_flag_outcomes_and_time_to_check():
    rows = [
        row(1, "A", "available", "occupied", 10),
        row(2, "A", "occupied", "potentially_unattended", 100, "timer"),
        row(3, "A", "potentially_unattended", "under_verification", 160, "staff"),
        row(4, "A", "under_verification", "available", 200, "staff"),
        row(5, "B", "occupied", "potentially_unattended", 300, "report"),
        row(6, "B", "potentially_unattended", "occupied", 400),
        row(7, "C", "occupied", "potentially_unattended", 500, "timer"),
        row(8, "D", "potentially_unattended", "available", 600, "replay restart"),
    ]
    out = compute(rows, {s: "z" for s in "ABCD"}, ZONES, 0, 1000)
    oc = out["outcomes"]["by_zone"]["z"]
    assert oc["Released by staff"] == 1 and oc["Owner returned"] == 1 and oc["Still open"] == 1
    k = out["kpis"]
    assert k["flags"] == 3 and k["staff_checked"] == 1 and k["median_check_s"] == 60 and k["reports"] == 1
    assert out["sources"] == {"Replay": 8}


def test_state_before_window_carries_in():
    rows = [row(1, "A", "available", "occupied", -500)]
    out = compute(rows, {"A": "z"}, ZONES, 0, 600)
    assert out["kpis"]["avg_utilisation"] == 100.0
    assert out["sources"] == {}                               # nothing logged inside the window
