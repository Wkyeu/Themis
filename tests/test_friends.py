from backend.friends import Friends

L1 = "link-aaaaaaaaaaaaaaaa"
L2 = "link-bbbbbbbbbbbbbbbb"


def seats(table):
    return lambda dev: table.get(dev)


def test_pending_until_the_friend_accepts_then_mutual():
    f = Friends()
    f.sync("alice", "Alice", False, [L1])
    assert f.statuses("alice", seats({})) == [{"link": L1, "status": "pending"}]
    f.sync("bob", "Bob", False, [L1])
    at = {"bob": ("P1", 100.0)}
    assert f.statuses("alice", seats(at))[0] == {"link": L1, "name": "Bob", "status": "seated", "seat": "P1", "since": 100.0}
    assert f.statuses("bob", seats(at))[0]["name"] == "Alice" and f.statuses("bob", seats(at))[0]["status"] == "away"


def test_pause_looks_like_away_and_removal_ends_both_ways():
    f = Friends()
    f.sync("alice", "Alice", False, [L1])
    f.sync("bob", "Bob", True, [L1])                       # Bob paused sharing
    at = {"bob": ("P1", 1.0), "alice": ("A1", 2.0)}
    assert f.statuses("alice", seats(at))[0]["status"] == "away"
    f.sync("alice", "Alice", False, [])                    # Alice removes Bob
    assert f.statuses("alice", seats(at)) == []
    assert f.statuses("bob", seats(at)) == [{"link": L1, "status": "pending"}]   # Bob no longer sees Alice


def test_a_link_joins_at_most_two_devices_and_bad_links_are_ignored():
    f = Friends()
    f.sync("alice", "Alice", False, [L1, "short", "bad link!"])
    f.sync("bob", "Bob", False, [L1])
    f.sync("mallory", "M", False, [L1, L2])
    assert f.links_of["mallory"] == {L2}
    assert f.statuses("alice", seats({"mallory": ("P1", 1)}))[0]["name"] == "Bob"


def test_names_are_trimmed():
    assert Friends.clean_name("  a   b  ") == "a b"
    assert Friends.clean_name("") == "A friend"
    assert len(Friends.clean_name("x" * 100)) == 30
