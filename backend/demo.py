"""Demo mode: try every feature without QR codes, friends or a staff passcode.

- A demo visitor's browser keeps a separate demo identity (see common.js), so
  starting or ending a demo never touches their real friends or points.
- Three sample friends (bots) are shared by all demo visitors. They check in at
  simulated seats, earn points, and accept a swap request after a few seconds.
  They are only ever friends with demo devices, so real students never see them.
- Demo visitors can check in to any free seat without scanning a QR code.
- Demo staff access is limited: actions only on simulated seats, no camera
  frames, no printable check-in QR codes, and a small number of assistant
  (Ask the data) questions — LLM calls cost money.

Friendship links are derived from the visitor's device ID, so a demo survives
the server restarting: starting again recreates the same links.
"""
from __future__ import annotations

import hashlib
import hmac
import time
from dataclasses import dataclass, field

BOTS = [
    # device id, display name, prefers a priority seat (so the swap request can be tried)
    ("demo-bot-mei-0001", "Mei", True),
    ("demo-bot-arjun-001", "Arjun", False),
    ("demo-bot-sofia-001", "Sofia", False),
]
BOT_HISTORY = {  # seconds studied on days ago 0..6, for an active leaderboard
    "demo-bot-mei-0001": [5400, 3600, 2700, 3000, 0, 1800, 2400],
    "demo-bot-arjun-001": [3000, 4800, 0, 2000, 3600, 0, 0],
    "demo-bot-sofia-001": [1800, 1900, 2200, 2500, 2600, 3000, 1850],
}
VISITOR_HISTORY = [0, 2400, 2100]   # the visitor: a 2-day streak to keep going
STAFF_PREFIX = "demo-staff:"


@dataclass
class Demo:
    secret: str
    visitors: set[str] = field(default_factory=set)
    bot_links: dict[str, list[str]] = field(default_factory=dict)     # bot -> links to visitors
    _nudge_seen: dict[int, float] = field(default_factory=dict)
    _vacated: set[int] = field(default_factory=set)
    _last_tick: float = 0.0
    _ask_used: dict[str, int] = field(default_factory=dict)   # demo staff questions, rate-limited (LLM cost)
    _wish_seen: dict[tuple[str, str], float] = field(default_factory=dict)   # (seat, visitor) -> first seen
    _away_until: dict[str, float] = field(default_factory=dict)              # bot -> back on the floor at
    leave_after_s: float = 8.0      # a wishlisted sample friend packs up after this long
    away_s: float = 60.0            # ...and stays off the floor this long
    return_after_s: float = 120.0   # Mei returns to a priority seat this long after a swap
    restage_after_s: float = 45.0   # after staff deal with the staged seat, leave a new bag this much later
    _staged_done: float = float("-inf")
    _had_staged: str | None = None
    _last_staged: str | None = None

    def is_bot(self, device: str) -> bool:
        return any(device == b[0] for b in BOTS)

    def link(self, visitor: str, bot: str) -> str:
        return "demo-" + hmac.new(self.secret.encode(), f"{visitor}|{bot}".encode(), hashlib.sha256).hexdigest()[:24]

    def staff_token(self, visitor: str) -> str:
        return STAFF_PREFIX + visitor

    def staff_visitor(self, token: str | None) -> str | None:
        if token and token.startswith(STAFF_PREFIX) and token[len(STAFF_PREFIX):] in self.visitors:
            return token[len(STAFF_PREFIX):]
        return None

    def ask_used(self, visitor: str) -> int:
        """Questions this demo visitor has put to the staff assistant. Counted after the LLM
        actually answers, so retried failures don't burn a demo visitor's allowance."""
        return self._ask_used.get(visitor, 0)

    def ask_charge(self, visitor: str) -> None:
        self._ask_used[visitor] = self._ask_used.get(visitor, 0) + 1

    # ---- start / end -------------------------------------------------------------------------
    def start(self, hub, visitor: str, name: str, now: float) -> dict:
        # Pages call this on every load to keep the demo alive, so only a new visitor resets the scene.
        fresh = visitor not in self.visitors
        self.visitors.add(visitor)
        friends = []
        for bot, bot_name, _ in BOTS:
            l = self.link(visitor, bot)
            links = self.bot_links.setdefault(bot, [])
            if l not in links:
                links.append(l)
            hub.friends.sync(bot, bot_name, False, links, True, max_links=10_000)
            friends.append({"link": l, "name": bot_name})
        if hub.points:
            week_ago = hub.points.day_of(now - 6 * 86400)
            seeded = hub.points.days([b[0] for b in BOTS] + [visitor], week_ago)
            for bot, hist in BOT_HISTORY.items():
                if not seeded[bot]:                      # only once, even across restarts
                    for ago, sec in enumerate(hist):
                        hub.points.add(bot, sec, now - ago * 86400)
            if not seeded[visitor]:
                for ago, sec in enumerate(VISITOR_HISTORY):
                    hub.points.add(visitor, sec, now - ago * 86400)
            hub.points.flush(now)
        self.place_bots(hub, now, fresh=fresh)
        return {"friends": friends, "staff_token": self.staff_token(visitor), "name": name}

    def end(self, hub, visitor: str) -> None:
        self.visitors.discard(visitor)
        for bot, bot_name, _ in BOTS:
            l = self.link(visitor, bot)
            links = self.bot_links.get(bot, [])
            if l in links:
                links.remove(l)
                hub.friends.sync(bot, bot_name, False, links, True, max_links=10_000)
        hub.friends.sync(visitor, "", False, [], False)
        # Clear everything this demo identity left on the floor: the next demo gets a new identity,
        # so leftover holds would otherwise block seats (e.g. keep Mei from her priority seat).
        a = hub.alloc
        a.checkout(visitor)
        for sid in list(a.queues):
            a.unwish(visitor, sid)
        for sid, h in list(a.holds.items()):
            if h.device == visitor:
                del a.holds[sid]
        for n in a.nudges.values():
            if n.requester == visitor and n.status == "pending":
                n.status = "expired"
        self._wish_seen = {k: t for k, t in self._wish_seen.items() if k[1] != visitor}

    # ---- keep the sample friends busy ----------------------------------------------------------
    def _leave(self, hub, bot: str, now: float, away_s: float = 0.0) -> None:
        """A sample friend packs up: their seat empties on the simulated floor."""
        seat = hub.alloc.seat_of(bot)
        if seat:
            hub.alloc.checkout(bot)
            if hub.sim:
                hub.sim.unpin(seat, now)
        if away_s:
            self._away_until[bot] = now + away_s

    def place_bots(self, hub, now: float, fresh: bool = False) -> None:
        """Seat each sample friend at a simulated seat and keep that seat occupied while they're there,
        so the map, the Friends tab and the swap flow always agree. `fresh` (a new demo visitor) seats
        everyone straight away and puts Mei back on a priority seat, so every demo starts the same."""
        sim = hub.sim
        if fresh:
            self._away_until.clear()
        views = hub.views()
        taken = set(hub.alloc.checkins) | set(hub.alloc.holds)

        def options_for():
            # never a seat someone has wishlisted, or the bot would sit right back down on it
            return [sid for sid, v in views.items()
                    if sid not in taken and not v["stale"] and hub.seats[sid].kind == "simulated"
                    and v["state"] in ("available", "occupied") and not hub.alloc.queues.get(sid)
                    and sid != (sim.staged if sim else None)]

        for bot, _, wants_priority in BOTS:
            if now < self._away_until.get(bot, 0):
                continue
            here = hub.alloc.seat_of(bot)
            if here:
                since = hub.alloc.checkins[here][1]
                moved_away = wants_priority and not views[here]["priority"]
                if not (moved_away and (fresh or now - since >= self.return_after_s)
                        and any(views[s]["priority"] for s in options_for())):
                    if sim:
                        sim.pin(here)
                    continue
                # Mei swapped earlier: once a priority seat is free again she goes back to one,
                # so the swap request can be tried again.
                self._leave(hub, bot, now)
                taken.discard(here)
            options = options_for()
            # their preferred kind of seat first, then a seat someone is already using (no visible jump), then by label
            options.sort(key=lambda s: (views[s]["priority"] != wants_priority, views[s]["state"] != "occupied", views[s]["label"]))
            if options:
                sid = options[0]
                hub.alloc.checkins[sid] = (bot, now)
                taken.add(sid)
                if sim:
                    sim.pin(sid)
        if sim:   # seats no sample friend is sitting at any more go back to normal simulation
            seated = {hub.alloc.seat_of(b) for b, _, _ in BOTS}
            for sid in list(sim.pinned - seated):
                sim.unpin(sid, now)

    def tick(self, hub, now: float) -> bool:
        changed = False
        # Bots accept a swap request a few seconds after it arrives. If no other seat is free to move to,
        # someone on the simulated floor leaves first, so the demo always shows a completed swap.
        views = hub.views()
        for n in list(hub.alloc.nudges.values()):
            if n.status == "pending" and self.is_bot(n.sitter):
                first = self._nudge_seen.setdefault(n.id, now)
                open_seat = any(not v["priority"] and hub.alloc._open(sid, v) for sid, v in views.items())
                if not open_seat and hub.sim and now - first < 30:
                    pinned = hub.sim.pinned
                    spare = [sid for sid, v in views.items()          # only seats simply in use: flagged seats need staff
                             if not v["priority"] and v["state"] == "occupied" and not v["stale"]
                             and hub.seats[sid].kind == "simulated" and sid not in pinned
                             and sid != hub.sim.staged
                             and sid not in hub.alloc.checkins and sid not in hub.alloc.holds]
                    if spare and n.id not in self._vacated:
                        hub.sim.vacate(sorted(spare, key=lambda s: views[s]["zone"] != views[n.seat]["zone"])[0], now)
                        self._vacated.add(n.id)
                    continue                             # wait until that seat shows as free
                if now - first >= 4:
                    try:
                        r = hub.alloc.respond(now, n.sitter, n.id, True, hub.views())
                        if r.new_seat:                   # actually move, so the visitor sees the swap happen
                            hub.alloc.checkin(now, n.sitter, r.new_seat, hub.views())
                            if hub.sim:
                                hub.sim.pin(r.new_seat)
                                hub.sim.unpin(n.seat, now)   # old seat empties -> the visitor's wishlist hold kicks in
                        changed = True
                    except ValueError:
                        pass
        # A demo visitor wishlisted a sample friend's seat and no swap request covers it (not a priority
        # seat, not the accessibility view, or a request was already used): the friend packs up after a
        # few seconds, so the visitor sees the seat free up and get held for them.
        waiting = set()
        for seat, q in hub.alloc.queues.items():
            ci = hub.alloc.checkins.get(seat)
            if not ci or not self.is_bot(ci[0]):
                continue
            if any(n.seat == seat and n.status == "pending" for n in hub.alloc.nudges.values()):
                continue                                  # the swap flow above handles it
            for e in q:
                if e.device in self.visitors:
                    key = (seat, e.device)
                    waiting.add(key)
                    if now - self._wish_seen.setdefault(key, now) >= self.leave_after_s:
                        self._leave(hub, ci[0], now, self.away_s)
                        changed = True
                        break
        self._wish_seen = {k: t for k, t in self._wish_seen.items() if k in waiting}
        changed |= self._keep_one_staged(hub, now)
        if now - self._last_tick >= 15 and self.visitors:
            self._last_tick = now
            self.place_bots(hub, now)
        return changed

    def _keep_one_staged(self, hub, now: float) -> bool:
        """While a demo runs, one ordinary simulated seat always has a bag left on it with nobody
        there, so visitors can try the staff check. It goes through the normal engine rules (flagged
        after the sped-up timer) and waits until a staff member verifies and releases or confirms it.
        Then, after a short pause, a bag is left at another seat."""
        sim = hub.sim
        if not sim:
            return False
        if not self.visitors:
            if sim.staged:                       # nobody is demoing: back to the normal simulated floor
                sim.unstage(now)
                return True
            return False
        if sim.staged:
            self._had_staged = sim.staged
            return False
        if self._had_staged:                     # staff just released or confirmed it: pause first
            self._last_staged, self._had_staged, self._staged_done = self._had_staged, None, now
        if now - self._staged_done < self.restage_after_s:
            return False
        views = hub.views()
        options = [sid for sid, v in views.items()
                   if hub.seats[sid].kind == "simulated" and not v["priority"] and not v["stale"]
                   and v["state"] in ("available", "occupied") and sid not in sim.pinned
                   and sid not in hub.alloc.checkins and sid not in hub.alloc.holds
                   and not hub.alloc.queues.get(sid)]
        if not options:
            return False
        # a different seat from last time; someone sitting there walks off, else an empty seat; by label
        options.sort(key=lambda s: (s == self._last_staged, views[s]["state"] != "occupied", views[s]["label"]))
        sim.stage(options[0])
        return True
