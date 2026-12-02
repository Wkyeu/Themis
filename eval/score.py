"""Score engine output against hand-labelled expected state timelines.

Labels (eval/labels.csv), one row per segment, times in seconds of clip time:
    clip,seat_id,start,end,state
    s3_take1,P1,0,4,available
    s3_take1,P1,4,30,occupied
    s3_take1,P1,30,999,potentially_unattended

Runs: eval/runs/<clip>.csv from `python -m cv.run --mode local --out ...`

    python eval/score.py                       # all clips with both labels and a run
    python eval/score.py --clips s3_take1 s5_take2 --tolerance 2

Metrics (per clip and overall)
  accuracy     share of 1 s samples where engine state == labelled state,
               ignoring samples within --tolerance of a label boundary
  wrong flags  episodes where the engine said potentially_unattended while the
               label said occupied (target 0: a wrong flag is worse than a missed one)
  missed flags labelled potentially_unattended segments the engine never flagged
"""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
FLAG = "potentially_unattended"


def load_labels(path: Path):
    segs = defaultdict(list)  # (clip, seat) -> [(start, end, state)]
    with path.open(newline="") as f:
        for r in csv.DictReader(f):
            segs[(r["clip"], r["seat_id"])].append((float(r["start"]), float(r["end"]), r["state"].strip()))
    return segs


def load_run(path: Path):
    series = defaultdict(list)  # seat -> [(t, state)]
    with path.open(newline="") as f:
        for r in csv.DictReader(f):
            series[r["seat_id"]].append((float(r["t"]), r["state"]))
    return series


def label_at(segs, t):
    for s, e, st in segs:
        if s <= t < e:
            return st
    return None


def near_boundary(segs, t, tol):
    return any(abs(t - s) < tol or abs(t - e) < tol for s, e, _ in segs)


def score_seat(segs, samples, tol):
    hit = total = 0
    wrong_eps, in_wrong = 0, False
    for t, st in samples:
        lab = label_at(segs, t)
        if lab is None:
            continue
        wrong = st == FLAG and lab == "occupied"
        if wrong and not in_wrong:
            wrong_eps += 1
        in_wrong = wrong
        if near_boundary(segs, t, tol):
            continue
        total += 1
        hit += st == lab
    missed = 0
    flag_segs = [(s, e) for s, e, st in segs if st == FLAG]
    for s, e in flag_segs:
        if not any(st == FLAG and s - tol <= t < e + tol for t, st in samples):
            missed += 1
    return hit, total, wrong_eps, missed, len(flag_segs)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--labels", default=HERE / "labels.csv", type=Path)
    ap.add_argument("--runs", default=HERE / "runs", type=Path)
    ap.add_argument("--clips", nargs="*")
    ap.add_argument("--tolerance", type=float, default=2.0)
    args = ap.parse_args(argv)

    labels = load_labels(args.labels)
    clips = sorted({c for c, _ in labels} if not args.clips else set(args.clips))
    rows, tot = [], [0, 0, 0, 0, 0]
    for clip in clips:
        run_path = args.runs / f"{clip}.csv"
        if not run_path.exists():
            print(f"skip {clip}: no run at {run_path}")
            continue
        run = load_run(run_path)
        c = [0, 0, 0, 0, 0]
        for (lc, seat), segs in labels.items():
            if lc != clip:
                continue
            for i, v in enumerate(score_seat(segs, run.get(seat, []), args.tolerance)):
                c[i] += v
        tot = [a + b for a, b in zip(tot, c)]
        rows.append((clip, *c))

    def pct(h, t):
        return f"{100 * h / t:.1f}%" if t else "n/a"

    print("\n| clip | accuracy | samples | wrong flags | missed flags |")
    print("|---|---|---|---|---|")
    for clip, h, t, w, m, f in rows:
        print(f"| {clip} | {pct(h, t)} | {t} | {w} | {m}/{f} |")
    h, t, w, m, f = tot
    print(f"| **all** | **{pct(h, t)}** | {t} | **{w}** | **{m}/{f}** |")
    ok = (t and h / t >= 0.9) and w == 0
    print(f"\nTargets: accuracy >= 90% and 0 wrong flags -> {'MET' if ok else 'NOT MET'}")


if __name__ == "__main__":
    main()
