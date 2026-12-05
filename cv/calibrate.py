"""Draw seat polygons on one camera frame and save them into the zone JSON.

  python -m cv.calibrate --source 0 --zone zones/proto.json
  python -m cv.calibrate --source videos/s1_take1.mp4 --at 2
  python -m cv.calibrate --source C:/data/cepdof/<sequence> --fps <rate> --zone zones/cepdof.json

Controls (in the window):
  left click  add a corner (4 corners per seat: chair plus the desk area in front)
  n           finish this seat and move to the next one
  u           undo last corner        r  restart this seat
  s           save and quit           q  quit without saving

Seats are filled in the order they appear in the zone file. The frame is
shown on screen only and never saved.
"""
import argparse
import json
from pathlib import Path

import cv2
import numpy as np

from .sources import open_source


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", required=True, help="camera index, video file, or folder of images")
    ap.add_argument("--fps", type=float, help="frame rate of an image folder (required for folders)")
    ap.add_argument("--zone", default="zones/proto.json")
    ap.add_argument("--at", type=float, default=0.0, help="seconds into the clip to grab the frame")
    ap.add_argument("--max-width", type=int, default=1280, help="shrink the window to fit this width")
    ap.add_argument("--max-height", type=int, default=720, help="shrink the window to fit this height")
    args = ap.parse_args(argv)

    is_cam = args.source.isdigit()
    cap = open_source(args.source, args.fps)
    if args.at and not is_cam:
        cap.set(cv2.CAP_PROP_POS_MSEC, args.at * 1000)
    for _ in range(5 if is_cam else 1):  # cameras need a few frames to settle
        ok, frame = cap.read()
    cap.release()
    if not ok:
        raise SystemExit(f"could not read a frame from {args.source}")

    path = Path(args.zone)
    zone = json.loads(path.read_text(encoding="utf-8"))
    seats = [s for s in zone["seats"] if s.get("source", "Live") in ("Live", "Replay")]
    polys = {s["id"]: [] for s in seats}
    idx, cur = 0, []

    # Display is scaled to fit the screen; points are stored in full-resolution
    # video pixels so they match what the detector sees.
    fh, fw = frame.shape[:2]
    scale = min(1.0, args.max_width / fw, args.max_height / fh)
    thick = max(2, round(2 / scale))
    font = 0.7 / scale

    def on_mouse(ev, x, y, *_):
        if ev == cv2.EVENT_LBUTTONDOWN and idx < len(seats):
            cur.append([round(x / scale), round(y / scale)])

    win = "Themis calibrate (not saved)"
    cv2.namedWindow(win)
    cv2.setMouseCallback(win, on_mouse)
    while True:
        vis = frame.copy()
        for sid, pts in polys.items():
            if pts:
                cv2.polylines(vis, [np.array(pts, np.int32)], True, (55, 160, 40), thick)
                cv2.putText(vis, sid, tuple(pts[0]), cv2.FONT_HERSHEY_SIMPLEX, font, (55, 160, 40), thick)
        for p in cur:
            cv2.circle(vis, tuple(p), round(5 / scale), (0, 160, 230), -1)
        if len(cur) > 1:
            cv2.polylines(vis, [np.array(cur, np.int32)], False, (0, 160, 230), thick)
        msg = f"Seat {seats[idx]['id']}: click corners, n=next" if idx < len(seats) else "All seats done: s=save"
        cv2.putText(vis, msg + "  u=undo r=reset s=save q=quit", (10, round(28 / scale)),
                    cv2.FONT_HERSHEY_SIMPLEX, font * 0.85, (255, 255, 255), thick)
        if scale < 1.0:
            vis = cv2.resize(vis, (round(fw * scale), round(fh * scale)), interpolation=cv2.INTER_AREA)
        cv2.imshow(win, vis)
        k = cv2.waitKey(30) & 0xFF
        if k == ord("u") and cur:
            cur.pop()
        elif k == ord("r"):
            cur.clear()
        elif k == ord("n") and idx < len(seats) and len(cur) >= 3:
            polys[seats[idx]["id"]] = list(cur)
            cur.clear()
            idx += 1
        elif k == ord("s"):
            # Pressing s straight after clicking corners (without n) keeps that seat too.
            if idx < len(seats) and len(cur) >= 3:
                polys[seats[idx]["id"]] = list(cur)
                cur.clear()
            break
        elif k == ord("q"):
            cv2.destroyAllWindows()
            print("quit without saving")
            return
    cv2.destroyAllWindows()

    done = {sid: p for sid, p in polys.items() if p}
    if not done:
        print("nothing saved: no seat had 3+ corners. Click the corners, then press n or s.")
        return
    zone["camera"] = {"width": fw, "height": fh}
    for s in zone["seats"]:
        if s["id"] in done:
            s["polygon"] = done[s["id"]]
    path.write_text(json.dumps(zone, indent=2) + "\n", encoding="utf-8")
    print(f"saved to {path} (frame {fw}x{fh}):")
    for sid, p in done.items():
        print(f"  {sid}: {p}")
    skipped = [s["id"] for s in seats if s["id"] not in done]
    if skipped:
        print(f"  not drawn (kept old outline): {skipped}")


if __name__ == "__main__":
    main()
