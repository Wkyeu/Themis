"""Run the detector on a camera or a recorded clip.

Modes
  live    camera -> smoothed per-seat facts -> POST /api/ingest (source "Live")
  replay  clip played at real speed -> same pipeline -> POST (source "Replay")
  local   clip processed as fast as possible, engine run locally, per-second
          states written to CSV for eval/score.py. Nothing is sent anywhere.

Privacy: by default frames stay in memory on this laptop and only per-seat
booleans are posted. --show opens a local preview window. --stream (opt-in)
also sends about one annotated, downscaled frame per second to the
staff-only camera panel; the server keeps only the latest frame, in memory.
Nothing is written to disk on either side.

Examples
  python -m cv.run --mode live   --source 0 --api https://themis.example.com --token $THEMIS_INGEST_TOKEN
  python -m cv.run --mode replay --source videos/s3_take1.mp4 --time-scale 60 --api http://localhost:8000 --token dev-token --loop
  python -m cv.run --mode local  --source videos/s3_take1.mp4 --time-scale 60 --out eval/runs/s3_take1.csv
  python -m cv.run --mode local  --source C:/data/cepdof/<sequence> --fps <rate> --zone zones/cepdof.json --show
"""
from __future__ import annotations

import argparse
import csv
import os
import sys
import threading
import time
from pathlib import Path

import cv2

from engine import EngineConfig, SeatEngine, Smoother
from .client import post, post_frame
from .detect import Detector
from .seats import assign, load_zone, seat_regions
from .sources import open_source

PERSON_BGR = (255, 160, 0)   # blue-ish
ITEM_BGR = (0, 200, 255)     # yellow-orange
STATE_TEXT = {"available": "Free", "occupied": "In use",
              "potentially_unattended": "Unattended?", "under_verification": "Staff checking"}


def label(img, text, xy, col, scale):
    """Text on a filled background so it stays readable over any footage."""
    (tw, th), base = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, scale, 2)
    x, y = xy
    y = max(y, th + base + 4)
    cv2.rectangle(img, (x, y - th - base - 4), (x + tw + 6, y), col, -1)
    cv2.putText(img, text, (x + 3, y - base - 2), cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 2)


STATE_BGR = {
    "available": (55, 160, 40), "occupied": (130, 120, 110),
    "potentially_unattended": (0, 160, 230), "under_verification": (220, 80, 140),
}


class Poster:
    """Sends the latest item on a background thread with `send(item)`. If the
    network is slow, older unsent items are replaced: only the newest matters."""

    def __init__(self, send):
        self.send = send
        self._cv = threading.Condition()
        self._pending = None
        threading.Thread(target=self._loop, daemon=True).start()

    def submit(self, item) -> None:
        with self._cv:
            self._pending = item
            self._cv.notify()

    def _loop(self):
        while True:
            with self._cv:
                while self._pending is None:
                    self._cv.wait()
                item, self._pending = self._pending, None
            self.send(item)


def draw_overlay(frame, dets, regions, engines, facts_now, boxes=True):
    """Seat outlines coloured by state, plus detection boxes. Returns a copy."""
    vis = frame.copy()
    if boxes:
        for d in dets:
            col = PERSON_BGR if d.is_person else ITEM_BGR
            x1, y1, x2, y2 = (int(v) for v in d.xyxy)
            cv2.rectangle(vis, (x1, y1), (x2, y2), col, 2)
            label(vis, f"{d.cls} {d.conf:.2f}", (x1, y1), col, 0.6)
    for r in regions:
        col = STATE_BGR.get(engines[r.id].state, (200, 200, 200))
        cv2.polylines(vis, [r.poly.astype("int32")], True, col, 4)
        p, b = facts_now[r.id]
        facts = ", ".join(n for n, v in (("person", p), ("belongings", b)) if v) or "empty"
        x, y = (int(v) for v in r.poly.min(axis=0))
        label(vis, f"{r.id}: {STATE_TEXT[engines[r.id].state]} ({facts})", (x, y), col, 0.9)
    return vis


def send_facts(api, token):
    def send(payload):
        res = post(api, token, payload)
        for tr in (res or {}).get("transitions", []):
            print(f"  {tr['seat_id']}: {tr['old']} -> {tr['new']} ({tr['reason']})")
    return send


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["live", "replay", "local"], required=True)
    ap.add_argument("--source", required=True, help="camera index (0), video file, or folder of images")
    ap.add_argument("--fps", type=float, help="frame rate of an image folder (required for folders)")
    ap.add_argument("--zone", default="zones/proto.json")
    ap.add_argument("--api", default=os.environ.get("THEMIS_API", "http://localhost:8000"))
    ap.add_argument("--token", default=os.environ.get("THEMIS_INGEST_TOKEN", "dev-token"))
    ap.add_argument("--time-scale", type=float, default=1.0)
    ap.add_argument("--det-fps", type=float, default=5.0, help="frames per second to run detection on")
    ap.add_argument("--smooth", type=float, default=2.0, help="smoothing window, seconds")
    ap.add_argument("--post-every", type=float, default=0.5, help="seconds between posts")
    ap.add_argument("--model", default="yolo11n.pt")
    ap.add_argument("--imgsz", type=int, default=640)
    ap.add_argument("--person-conf", type=float, default=0.40)
    ap.add_argument("--belongings-conf", type=float, default=0.25)
    ap.add_argument("--person-overlap", type=float, default=0.25)
    ap.add_argument("--out", help="local mode: CSV of per-second engine states")
    ap.add_argument("--loop", action="store_true", help="replay mode: restart the clip at the end")
    ap.add_argument("--show", action="store_true", help="local preview window (never saved)")
    ap.add_argument("--no-boxes", action="store_true", help="--show/--stream without detection boxes")
    ap.add_argument("--stream", action="store_true",
                    help="send ~1 annotated frame/s to the staff-only camera panel (kept in server memory only)")
    ap.add_argument("--stream-every", type=float, default=1.0, help="seconds between streamed frames")
    ap.add_argument("--stream-width", type=int, default=960, help="width of streamed frames in pixels")
    args = ap.parse_args(argv)

    if args.mode == "live" and not str(args.source).isdigit():
        ap.error("live mode expects a camera index; use --mode replay for files")
    if args.mode != "live" and not Path(args.source).exists():
        ap.error(f"no such clip: {args.source}")

    zone = load_zone(args.zone)
    det = Detector(args.model, args.imgsz, person_conf=args.person_conf, belongings_conf=args.belongings_conf)
    cap = open_source(args.source, args.fps)
    if not cap.isOpened():
        sys.exit(f"cannot open source {args.source}")
    fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
    w, h = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    regions = seat_regions(zone, (w, h))
    if not regions:
        sys.exit("zone has no camera seats with polygons; run cv/calibrate.py first")
    print(f"[run] {args.mode} {args.source} {w}x{h}@{fps:.1f} seats={[r.id for r in regions]} time_scale={args.time_scale}")

    smooth = {r.id: (Smoother(args.smooth), Smoother(args.smooth)) for r in regions}
    engines = {r.id: SeatEngine(r.id, EngineConfig(time_scale=args.time_scale)) for r in regions}
    source_label = "Live" if args.mode == "live" else "Replay"
    stride = max(1, round(fps / args.det_fps)) if args.mode != "live" else 1
    min_gap = 1.0 / args.det_fps

    out_rows, next_sample = [], 0.0
    frame_idx, last_post, last_det = 0, 0.0, 0.0
    wall_start = time.time()
    facts_now = {r.id: (False, False) for r in regions}
    poster = Poster(send_facts(args.api, args.token)) if args.mode != "local" else None
    if args.stream and args.mode == "local":
        ap.error("--stream needs --mode live or replay")
    zone_id = zone.get("id", "zone")
    framer = Poster(lambda jpg: post_frame(args.api, args.token, zone_id, jpg, source_label)) if args.stream else None
    last_frame = 0.0
    if framer:
        print(f"[run] streaming ~1 frame every {args.stream_every:g}s to the staff camera panel (zone '{zone_id}')")
    stats = {"n": 0, "det_s": 0.0, "skipped": 0, "since": time.time()}

    try:
        while True:
            if args.mode == "replay":
                # Stay in sync with the wall clock: if detection is slower than
                # real time, skip frames (grab() avoids converting them).
                target = int((time.time() - wall_start) * fps)
                ended = False
                while frame_idx < target - 1:
                    if not cap.grab():
                        ended = True
                        break
                    frame_idx += 1
                    stats["skipped"] += 1
                ok, frame = (False, None) if ended else cap.read()
            else:
                ok, frame = cap.read()
            if not ok:
                if args.mode == "replay" and args.loop:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    frame_idx, wall_start = 0, time.time()  # restart pacing
                    print("[run] clip restarted (--loop)")
                    continue
                break
            frame_idx += 1
            video_t = frame_idx / fps

            if args.mode == "live":
                t = time.time()
                if t - last_det < min_gap:
                    continue
                last_det = t
            elif args.mode == "replay":
                ahead = video_t - (time.time() - wall_start)
                if ahead > 0:
                    time.sleep(ahead)  # play at real speed so server timers see real time
                t = time.time()
                if t - last_det < min_gap:
                    continue
                last_det = t
            else:
                if frame_idx % stride:
                    continue
                t = video_t

            t0 = time.time()
            dets = det(frame)
            stats["n"] += 1
            stats["det_s"] += time.time() - t0
            if time.time() - stats["since"] >= 5:
                span = time.time() - stats["since"]
                msg = f"[run] {stats['n'] / span:.1f} detections/s, {1000 * stats['det_s'] / max(stats['n'], 1):.0f} ms each"
                if args.mode == "replay":
                    msg += f", clip at {video_t:.0f}s"
                    if stats["skipped"]:
                        msg += f", skipped {stats['skipped']} frames to keep real time"
                print(msg)
                stats.update(n=0, det_s=0.0, skipped=0, since=time.time())
            raw = assign(regions, dets, args.person_overlap)
            for sid, (p, b) in raw.items():
                sp, sb = smooth[sid]
                facts_now[sid] = (sp.update(t, p), sb.update(t, b))

            if args.mode == "local":
                for sid, (p, b) in facts_now.items():
                    tr = engines[sid].step(t, p, b)
                    if tr:
                        print(f"  t={t:7.1f}s  {sid}: {tr.old} -> {tr.new} ({tr.reason})")
                while t >= next_sample:
                    for sid, e in engines.items():
                        p, b = facts_now[sid]
                        out_rows.append({"t": round(next_sample, 1), "seat_id": sid, "state": e.state,
                                         "person": int(p), "belongings": int(b)})
                    next_sample += 1.0
            elif t - last_post >= args.post_every:
                last_post = t
                payload = {"source": source_label, "time_scale": args.time_scale,
                           "seats": [{"seat_id": s, "person": p, "belongings": b} for s, (p, b) in facts_now.items()]}
                poster.submit(payload)  # sent in the background; never blocks the video
                for e in engines.values():  # keep a local mirror for the preview window
                    e.step(t, *facts_now[e.seat_id])

            if framer and t - last_frame >= args.stream_every:
                last_frame = t
                vis = draw_overlay(frame, dets, regions, engines, facts_now, not args.no_boxes)
                sc = min(1.0, args.stream_width / vis.shape[1])
                if sc < 1.0:
                    vis = cv2.resize(vis, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
                ok_jpg, jpg = cv2.imencode(".jpg", vis, [cv2.IMWRITE_JPEG_QUALITY, 70])
                if ok_jpg:
                    framer.submit(jpg.tobytes())

            if args.show:
                vis = draw_overlay(frame, dets, regions, engines, facts_now, not args.no_boxes)
                sc = min(1.0, 1280 / vis.shape[1], 720 / vis.shape[0])
                if sc < 1.0:
                    vis = cv2.resize(vis, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA)
                cv2.imshow("Themis preview (not saved)", vis)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
    except KeyboardInterrupt:
        pass
    finally:
        cap.release()
        if args.show:
            cv2.destroyAllWindows()

    if args.mode == "local":
        out = Path(args.out or f"eval/runs/{Path(args.source).stem}.csv")
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", newline="") as f:
            wr = csv.DictWriter(f, fieldnames=["t", "seat_id", "state", "person", "belongings"])
            wr.writeheader()
            wr.writerows(out_rows)
        print(f"[run] wrote {len(out_rows)} samples to {out}")


if __name__ == "__main__":
    main()
