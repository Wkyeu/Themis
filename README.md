# Themis

**For students who can't afford to circle library floors looking for a seat.** Themis uses camera detection to tell seats with a person apart from seats that only hold belongings, and shows a live, accessibility-aware seat map.

Built for ILMUcode: Jom Bina in one week, for one real user: Mr. Wong, a friend on crutches. Proven in a **small prototype study zone with consenting friends**. Themis is not deployed in a library.

## How it works

```
camera / clip ─► detector (YOLO) ─► per-seat facts: person? belongings?  (runs on the laptop)
                                         │  POST /api/ingest (booleans only)
                                         ▼
                 FastAPI: state engine (4 states, timers) + SQLite state log
                    ├─ /         landing page          /signin  choose a view (no student accounts)
                    ├─ /app      student map: free seats, needs filters, source labels
                    ├─ /friends  friends' seats (while checked in), study groups
                    ├─ /leaderboard  friends-only daily/weekly study points and streaks
                    │            /app?view=access  accessibility view: priority seats first
                    └─ /staff    staff: flagged seats → verify → confirm / release, camera, analytics
```

| State | Meaning |
|---|---|
| **Free** (available) | Nobody and nothing on the seat |
| **In use** (occupied) | A person is using it |
| **Unattended?** (potentially unattended) | Belongings, no person, for `T_away`. A prompt for staff, **never a verdict** |
| **Staff checking** (under verification) | Staff picked up the flag; only staff release returns it to Free |

Timers: `T_sit` 10 s, `T_away` 20 min, `T_clear` 2 min, smoothing window 2 s. `--time-scale 60` makes 20 min play as 20 s in demos. The smoothing window is not scaled, because it absorbs detector noise. Rules and the full transition table are in [`engine/state_engine.py`](engine/state_engine.py).

Every seat shows its data source on the map without clicking: **LIVE**, **REPLAY** (recorded clip through the same pipeline), **SIM** (simulated filler, never presented as detected) or **MANUAL**.

## Project layout

```
backend/    FastAPI server: API, SQLite state log, simulated filler seats
cv/         computer vision on the laptop: YOLO detector, seat matching, runner, calibration, fake feed
engine/     four-state seat engine + smoothing (shared by backend and cv)
frontend/   student page (index.html) and staff page (staff.html), plain HTML/JS
zones/      seat layouts: map positions, camera outlines, accessibility flags
videos/     recorded scenario clips (gitignored: they show people)
recordings/ per-second detector facts from those clips (yes/no only) for the always-on demo
eval/       hand labels + scoring script for the scenario suite
tests/      pytest suite
```

## Quick start

```bash
# server + tests (any Python ≥3.11)
python -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest -q
.venv/bin/uvicorn backend.main:app --reload          # http://localhost:8000 → Sign in → Student / accessibility / Staff (passcode: staff)

# no camera yet? scripted feed, shown as SIM on the map
.venv/bin/python -m cv.fake_feed --api http://localhost:8000
# always-on demo: simulated Level 2 (SIM) + looped real detector output (REPLAY)
THEMIS_SIMULATE=1 THEMIS_DEMO_REPLAY=recordings/s3_take1.csv .venv/bin/uvicorn backend.main:app --reload
```

The staff page's **Ask the data** panel (natural-language questions about occupancy and flags) calls the
ILMUcode API and is off until you set `THEMIS_LLM_API_KEY`. Optional: `THEMIS_LLM_BASE_URL`,
`THEMIS_LLM_MODEL`. The model only picks from fixed query tools over the state log — it never writes SQL
and only ever sees aggregate counts.

### Detector (laptop)
Use **Python 3.12** for PyTorch wheels. On WSL2 the webcam isn't reachable, so run live mode from Windows Python. Replay and local modes work anywhere.

```bash
pip install -r requirements-cv.txt
python -m cv.calibrate --source 0                  # draw seat polygons, saved to zones/proto.json
python -m cv.run --mode live   --source 0 --api https://<your-app> --token <INGEST_TOKEN>
python -m cv.run --mode replay --source videos/s3_take1.mp4 --time-scale 60 --api ... --token ... --loop
python -m cv.run --mode live   --source 0 --api ... --token ... --stream   # opt-in: staff camera panel
python -m cv.run --mode local  --source videos/s3_take1.mp4 --time-scale 60 --show
```

### Deploy (Render free tier)
Push to GitHub, go to Render, then **New → Blueprint** and pick this repo (`render.yaml`). Set `THEMIS_STAFF_PASSCODE`. Copy the generated `THEMIS_INGEST_TOKEN` to the laptop. Add `THEMIS_LLM_API_KEY` to enable the staff "Ask the data" assistant. The free disk is ephemeral, so download `/api/log.csv` after sessions you want to keep.

**Always-on demo.** Visitors see activity even when the laptop is off:
- **REPLAY seats:** the server loops `recordings/s3_take1.csv`, the detector's per-second yes/no output from a real clip (no images). It plays at ×60, holds the end state for 30 s, then restarts; the restart is logged as `replay restart`. When the laptop sends live or replay data, it takes over within a second.
- **SIM seats:** a separate "Level 2 quiet area (simulated)" zone.

Both are configured in `render.yaml`. To refresh the recording, see [`recordings/README.md`](recordings/README.md).

## Testing

1. **Engine unit tests:** `pytest`. They cover smoothing, each timer firing just after its threshold, a returning owner, staff verify/confirm/release, `time_scale`, and the HTTP loop end to end.
2. **Scenario suite:** record scenarios 1–9 into `videos/` (gitignored). Hand-label the expected timelines in `eval/labels.csv`, run each clip with `--mode local --out eval/runs/<clip>.csv`, then run `python eval/score.py`. Tune on Day 1 takes and score on fresh Day 5 takes.
3. **Day 1 scenario check:** one seat, Day 1 tuning takes, judged by watching `--show` and the printed state changes. These are not the final numbers.

| # | Scenario | Result |
|---|---|---|
| 1 | All chairs empty | ✅ Stays Free |
| 2 | Two people sit down | ⏸ Not yet tested (single-desk setup) |
| 3 | Belongings left, owner walks away | ✅ Flagged Unattended? after `T_away` |
| 4 | Leaves without belongings | ✅ Free after `T_clear` |
| 5 | Owner returns | ✅ Back to In use |
| 6 | Sits still, head down, laptop | ✅ Stays In use |
| 7 | Partly hidden behind another person | ⏸ Not yet tested (single-desk setup) |
| 8 | Only stationery left (pens, pencil case) | ⚠️ **Limitation:** not detected, so the seat is not flagged |
| 9 | Dimmed lights / glare | ✅ Same as scenario 3 |

4. **Final results** *(Day 5, fresh takes, scored with `eval/score.py`)*:

| Metric | Target | Result |
|---|---|---|
| State accuracy per seat | ≥ 90% | – |
| Wrong flags (occupied seat flagged) | 0 | – |
| Missed flags (bags, laptops) | 0 | – |
| Latency, event to student map | ≤ 5 s | – |

Known limitations:
- **Stationery, papers and files aren't detected** (scenario 8, and on CEPDOF). The pretrained model has no class for pens, pencil cases, paper or folders, so a seat held only by these looks Free. As a fallback, students can tap **Ask staff to check this seat**, which goes into the same state model. A fix would need custom training, which is out of scope this week.
- Staff standing at a flagged seat can count as a person returning.
- Scenarios 2 and 7 (two seats, a neighbour partly hiding someone) are untested on our own footage until there's a second desk.
- **Overhead fisheye cameras are harder.** On a CEPDOF sequence (4 seats, overhead fisheye, 2048×2048), people near the edge of the image kept dropping out at the default detection size, which delayed In use. Running with `--imgsz 1280` made detection noticeably faster and steadier. Themis works best with an angled camera, as in our own clips.

Dataset: CEPDOF (Challenging Events for Person Detection from Overhead Fisheye images), used for offline testing only, under its research licence. *(Add the authors' requested citation here.)*

## Privacy and ethics
- Only consenting friends are filmed, in a space we're allowed to use. No strangers.
- No face recognition, no identity and no tracking. The detector answers only "person present" and "belongings present" per seat.
- **By default, no images leave the laptop.** Only per-seat yes/no facts and timestamps go to the server, and clips are never committed.
- **Staff camera panel (opt-in).** Running the detector with `--stream` sends about one annotated, downscaled frame per second to the staff view:
  - staff passcode required, and never exposed through the public API
  - the server keeps only the **latest frame per camera, in memory**, never on disk, and forgets it 30 s after the stream stops
  - staff can hide the panel, and nothing is fetched while it's hidden
  - for a real deployment: blur faces, restrict access to named staff, and agree retention rules with the library and the university, in line with Malaysian data-protection rules
  - dataset footage (e.g. CEPDOF) is only shown if its licence allows it
- Humans decide. There is no automatic eviction, and belongings are never treated as proof of misuse.
- Accessibility preferences stay in the browser (localStorage), with no accounts and no health data stored. Choosing the **accessibility view** needs no proof or disclosure; it only changes how seats are ranked on that device.
- **Priority seats** (`priority_seat` in `zones/*.json`) come first in the accessibility view. In the standard view they stay visible and tagged, but aren't suggested unless nothing else is free.
- **Seat check-in, wishlist and gentle swaps** (all optional, anonymous device IDs, in server memory only):
  - Each desk has a QR code (staff page → *Seat QR codes*). Scanning it checks that device in. The camera still only sees "person present"; the QR is what lets Themis reach the person in that seat.
  - Students can wishlist up to 3 seats that aren't free. When one frees up it is **held** for the first in line for 5 minutes (accessibility view first, then first come). Holds are shown on the map but nothing is enforced physically; if someone else sits down, the holder goes back to the front of the line.
  - If a student in the accessibility view wishlists a **priority seat**, no priority seat is free, and the person in it has checked in, that person is asked **once per sitting**: "Could you swap seats?" Saying yes holds the best free non-priority seat for them. Saying no has no consequence, and the requester is never told who declined. Requests are rate-limited per device.
  - Print the QR codes from the **deployed** site, so they point at its address. `THEMIS_QR_SECRET` signs them; reprint if it changes.
- **Friends and study groups** (`/friends`, all opt-in):
  - Friendships are **mutual**: you share a one-time invite link or QR, they accept, and you each appear in the other's list. Each friendship is a random code kept on both phones, with a chosen display name and no account.
  - Friends see your **seat only while you're checked in by QR**. *Pause sharing* hides it, and paused looks the same as not checked in. Removing a friend stops sharing both ways. No location history is kept.
  - **Study groups** are saved on your device. They show where members are sitting, and *Find seats together* suggests free seats next to them, or the closest cluster of free seats.
- **Study points and leaderboards** (`/leaderboard`, friends only):
  - **1 point per 5 minutes** checked in by QR at your seat. A day with **30+ minutes** keeps your streak, and each streak day adds 2 × streak points (up to +14). There is no daily cap.
  - **Hogging earns nothing.** While your seat is flagged *Unattended?* or *Staff checking*, points pause. A staff *confirm* credits that time; a staff *release* discards it and ends the check-in.
  - Daily and weekly boards show **you and your accepted friends only**. You can hide your points from friends' boards. Only per-day totals are stored (`study` table), never seats or times of day.
  - Time follows the seat's time scale, so a ×60 replay demo earns ×60.
  - **Limitation:** on Render's free plan the SQLite file resets on every redeploy or restart, so points and streaks reset too. A real deployment needs a persistent disk or a hosted database.
- **Demo accounts** (*Sign in → Try the demo*), for judges and first-time visitors:
  - A separate demo identity on the device: starting or exiting a demo never touches real friends, points or check-ins, and *Exit demo* wipes the demo data.
  - Three sample friends (Mei, Arjun, Sofia) are bots. They check in at **simulated** seats, earn points, and accept a swap request after a few seconds. They're only ever friends with demo visitors, so real students never see them.
  - **One simulated seat always has a bag left on it** while a demo runs, so visitors can try the staff check. It is flagged by the normal engine rules (after the sped-up timer), waits until staff verify and release or confirm it, and about 45 s later a bag is left at another ordinary (non-priority) seat. REPLAY and LIVE seats are never staged.
  - Demo visitors can check in to a free seat without a QR code, which starts their points. A demo bar on every page switches between Student, Accessibility and Staff.
  - **Demo staff access is limited:** verify, confirm and release work on simulated seats only, analytics are visible, and the camera feed and printable check-in QR codes need the real staff passcode.

## Future work (out of scope this week)
Real library CCTV integration (with permission), booking/reservations, a native app, hardware sensors.
