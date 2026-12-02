"""Scripted feed for development and as a last-resort demo backup.

Posts per-seat facts for the prototype zone without any camera or model.
Everything it sends is labelled source="Simulated" on the map, so it is
never presented as detected.

  python -m cv.fake_feed --api http://localhost:8000 --token dev-token

Timeline (seconds, repeats every 120 s), with time_scale 60 by default:
  P1  sits at 5, walks away leaving a bag at 25  -> flagged ~20 s later
  P2  sits at 5 and stays
  P3  sits at 10, leaves with belongings at 50  -> Available ~2 s later
  P4  empty
"""
import argparse
import os
import time

from .client import post

CYCLE = 120.0


def facts(seat: str, t: float):
    t %= CYCLE
    if seat == "P1":
        return (5 <= t < 25, 5 <= t)
    if seat == "P2":
        return (5 <= t, 5 <= t)
    if seat == "P3":
        return (10 <= t < 50, 10 <= t < 50)
    return (False, False)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--api", default=os.environ.get("THEMIS_API", "http://localhost:8000"))
    ap.add_argument("--token", default=os.environ.get("THEMIS_INGEST_TOKEN", "dev-token"))
    ap.add_argument("--time-scale", type=float, default=60.0)
    ap.add_argument("--seats", default="P1,P2,P3,P4")
    args = ap.parse_args(argv)
    seats = args.seats.split(",")
    start = time.time()
    print(f"[fake] posting Simulated facts for {seats} to {args.api} (Ctrl+C to stop)")
    try:
        while True:
            t = time.time() - start
            payload = {"source": "Simulated", "time_scale": args.time_scale,
                       "seats": [{"seat_id": s, "person": p, "belongings": b}
                                 for s in seats for p, b in [facts(s, t)]]}
            res = post(args.api, args.token, payload)
            for tr in (res or {}).get("transitions", []):
                print(f"  t={t:5.1f}  {tr['seat_id']}: {tr['old']} -> {tr['new']} ({tr['reason']})")
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
