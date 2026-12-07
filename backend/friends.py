"""Friends who can see each other's seat, only while checked in.

There are no accounts. Each friendship is a random *link* code that only the
two phones know (made when one shares an invite and the other accepts it).
Phones keep their links and display name on the device and re-announce them
whenever Themis is open, so friendships survive the server forgetting its
memory on restart.

- A link joins at most two devices; a third device presenting it is ignored.
- A friend's seat is shown only while they are checked in by QR and haven't
  paused sharing. Paused and not-checked-in look the same to friends.
- Removing a friend = the phone stops announcing that link. The server drops
  it immediately, so neither side sees the other any more.
- No history is kept: only "who is at which seat right now".
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

LINK_RE = re.compile(r"^[A-Za-z0-9_-]{16,64}$")
MAX_LINKS = 50
MAX_NAME = 30


@dataclass
class Friends:
    members: dict[str, dict[str, str]] = field(default_factory=dict)   # link -> {device: name}
    links_of: dict[str, set[str]] = field(default_factory=dict)        # device -> links
    paused: dict[str, bool] = field(default_factory=dict)              # device -> sharing paused
    on_board: dict[str, bool] = field(default_factory=dict)            # device -> shows points to friends

    @staticmethod
    def clean_name(name: str) -> str:
        name = " ".join((name or "").split())[:MAX_NAME]
        return name or "A friend"

    def sync(self, device: str, name: str, paused: bool, links: list[str], board: bool = True,
             max_links: int = MAX_LINKS) -> None:
        links = [l for l in dict.fromkeys(links) if LINK_RE.match(l)][:max_links]
        name = self.clean_name(name)
        old = self.links_of.get(device, set())
        for l in old - set(links):                      # removed friends: stop sharing both ways
            self.members.get(l, {}).pop(device, None)
            if not self.members.get(l):
                self.members.pop(l, None)
        kept = set()
        for l in links:
            m = self.members.setdefault(l, {})
            if device in m or len(m) < 2:
                m[device] = name
                kept.add(l)
        self.links_of[device] = kept | {l for l in links if device in self.members.get(l, {})}
        self.paused[device] = bool(paused)
        self.on_board[device] = bool(board)

    def friends_of(self, device: str) -> dict[str, str]:
        """Accepted friends: other device -> their display name."""
        out = {}
        for l in self.links_of.get(device, set()):
            for d, n in self.members.get(l, {}).items():
                if d != device:
                    out[d] = n
        return out

    def name_of(self, device: str) -> str | None:
        for l in self.links_of.get(device, set()):
            if device in self.members.get(l, {}):
                return self.members[l][device]
        return None

    def statuses(self, device: str, seat_of) -> list[dict]:
        """seat_of(device) -> (seat_id, since) or None, from the check-in records."""
        out = []
        for l in sorted(self.links_of.get(device, set())):
            others = {d: n for d, n in self.members.get(l, {}).items() if d != device}
            if not others:
                out.append({"link": l, "status": "pending"})
                continue
            other, name = next(iter(others.items()))
            at = None if self.paused.get(other) else seat_of(other)
            out.append({"link": l, "name": name, "status": "seated" if at else "away",
                        "seat": at[0] if at else None, "since": at[1] if at else None})
        return out
