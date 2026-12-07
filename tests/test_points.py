from datetime import date, datetime, timedelta, timezone

from backend.points import Points

TZ = timezone(timedelta(hours=8))
NOON = datetime(2026, 12, 7, 12, 0, tzinfo=TZ).timestamp()


def test_counts_in_use_time_and_holds_flagged_time(tmp_path):
    p = Points(str(tmp_path / "p.db"))
    p.accrue("dev", "P1", "occupied", False, 600, NOON)
    p.accrue("dev", "P1", "potentially_unattended", False, 300, NOON)
    p.accrue("dev", "P1", "occupied", True, 999, NOON)          # feed offline: nothing
    hist = p.days(["dev"], date(2026, 12, 7))["dev"]
    assert hist[date(2026, 12, 7)] == 600
    p.credit("P1", NOON)                                        # staff confirmed in use
    assert p.days(["dev"], date(2026, 12, 7))["dev"][date(2026, 12, 7)] == 900


def test_release_forfeits_flagged_time(tmp_path):
    p = Points(str(tmp_path / "p.db"))
    p.accrue("dev", "P1", "under_verification", False, 1200, NOON)
    p.forfeit("P1")
    p.credit("P1", NOON)
    assert p.days(["dev"], date(2026, 12, 7))["dev"] == {}


def test_points_and_streak_bonus():
    d = date(2026, 12, 7)
    hist = {d - timedelta(days=2): 1800, d - timedelta(days=1): 1800, d: 3600}
    s = Points.score(hist, d, d)
    # 3600 s = 12 points; 3rd streak day -> +2*3
    assert s == {"points": 12 + 6, "minutes": 60, "streak": 3}
    week = Points.score(hist, d - timedelta(days=2), d)
    assert week["points"] == (6 + 2) + (6 + 4) + (12 + 6)


def test_streak_survives_until_today_qualifies_and_breaks_on_gap():
    d = date(2026, 12, 7)
    assert Points.score({d - timedelta(days=1): 1800}, d, d)["streak"] == 1    # today not done yet
    assert Points.score({d - timedelta(days=2): 1800}, d, d)["streak"] == 0    # gap yesterday
    assert Points.score({d: 1799}, d, d)["streak"] == 0                         # under 30 min


def test_day_boundary_uses_library_time(tmp_path):
    p = Points(str(tmp_path / "p.db"))
    late = datetime(2026, 12, 7, 23, 59, tzinfo=TZ).timestamp()
    p.accrue("dev", "P1", "occupied", False, 60, late)
    p.accrue("dev", "P1", "occupied", False, 60, late + 120)    # 00:01 next day
    h = p.days(["dev"], date(2026, 12, 7))["dev"]
    assert h == {date(2026, 12, 7): 60, date(2026, 12, 8): 60}
