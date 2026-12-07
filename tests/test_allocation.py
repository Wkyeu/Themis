import pytest

from backend.allocation import Allocation


def views(**states):
    """seat=state shorthand; seats starting with 'P' are priority seats."""
    return {s: {"state": st, "stale": False, "priority": s.startswith("P"), "zone": "z", "label": s}
            for s, st in states.items()}


def test_wishlist_soft_hold_goes_to_accessibility_first_then_fifo():
    a = Allocation(hold_s=300)
    v = views(P1="occupied", A1="occupied")
    a.wish(0, "std", "A1", priority=False, views=v)
    a.wish(5, "acc", "A1", priority=True, views=v)
    v["A1"]["state"] = "available"
    assert a.tick(10, v)
    assert a.holds["A1"].device == "acc"          # accessibility view first
    assert a.me("std")["wishlist"] == [{"seat": "A1", "position": 1}]
    a.tick(311, v)                                 # acc didn't come: hold lapses, next in line
    assert a.holds["A1"].device == "std"


def test_cannot_wishlist_a_free_seat_or_more_than_three():
    a = Allocation()
    v = views(A1="available", A2="occupied", A3="occupied", A4="occupied", A5="occupied")
    with pytest.raises(ValueError):
        a.wish(0, "d", "A1", False, v)
    for s in ("A2", "A3", "A4"):
        a.wish(0, "d", s, False, v)
    with pytest.raises(ValueError):
        a.wish(0, "d", "A5", False, v)


def test_hold_blocks_other_checkins_and_is_lost_if_someone_else_sits():
    a = Allocation()
    v = views(A1="occupied")
    a.wish(0, "me", "A1", False, v)
    v["A1"]["state"] = "available"
    a.tick(1, v)
    with pytest.raises(ValueError):
        a.checkin(2, "other", "A1", v)
    v["A1"]["state"] = "occupied"                  # someone sat down anyway
    a.tick(3, v)
    assert "A1" not in a.holds
    assert a.me("me")["wishlist"] == [{"seat": "A1", "position": 1}]   # back at the front


def test_holder_checks_in_and_checkin_ends_when_seat_stays_free():
    a = Allocation(checkin_grace_s=120)
    v = views(A1="occupied")
    a.wish(0, "me", "A1", False, v)
    v["A1"]["state"] = "available"
    a.tick(1, v)
    a.checkin(2, "me", "A1", v)
    assert "A1" not in a.holds and a.me("me")["checkin"]["seat"] == "A1"
    a.tick(100, v)
    assert a.seat_of("me") == "A1"                 # grace: camera hasn't seen them sit yet
    a.tick(200, v)
    assert a.seat_of("me") is None


def test_nudge_only_from_accessibility_view_on_priority_seat_when_none_free():
    a = Allocation()
    v = views(P1="occupied", P2="occupied", A1="available")
    a.checkin(0, "sitter", "P1", v)
    assert a.wish(1, "std", "P1", priority=False, views=v) is None          # standard view never nudges
    n = a.wish(2, "acc", "P1", priority=True, views=v)
    assert n and n.sitter == "sitter"
    assert a.me("sitter")["nudge"] == {"id": n.id, "seat": "P1"}
    assert a.wish(3, "acc2", "P1", priority=True, views=v) is None          # once per sitting


def test_no_nudge_when_a_priority_seat_is_free():
    a = Allocation()
    v = views(P1="occupied", P2="available")
    a.checkin(0, "sitter", "P1", v)
    with pytest.raises(ValueError):
        a.wish(1, "acc", "P2", True, v)                                  # P2 is free: just go
    assert a.wish(1, "acc", "P1", True, v) is None


def test_accepting_auto_assigns_best_non_priority_seat_and_requester_is_told():
    a = Allocation()
    v = views(P1="occupied", A2="available", A1="available", P3="available")
    v["P3"]["state"] = "occupied"
    a.checkin(0, "sitter", "P1", v)
    n = a.wish(1, "acc", "P1", True, v)
    r = a.respond(2, "sitter", n.id, True, v)
    assert r.status == "accepted" and r.new_seat == "A1"                 # best = same zone, then label
    assert a.holds["A1"].device == "sitter" and a.holds["A1"].reason == "relocation"
    assert a.me("acc")["asked"] == [{"seat": "P1", "status": "offered"}]


def test_declining_is_private_and_no_seat_means_no_move():
    a = Allocation()
    v = views(P1="occupied", A1="occupied")
    a.checkin(0, "sitter", "P1", v)
    n = a.wish(1, "acc", "P1", True, v)
    assert a.respond(2, "sitter", n.id, True, v).status == "no_seat"     # nowhere to move to
    a2 = Allocation()
    a2.checkin(0, "sitter", "P1", v)
    n2 = a2.wish(1, "acc", "P1", True, v)
    a2.respond(2, "sitter", n2.id, False, v)
    assert a2.me("acc")["asked"] == [{"seat": "P1", "status": "asked"}]  # never told who declined
    with pytest.raises(ValueError):
        a2.respond(3, "sitter", n2.id, True, v)
