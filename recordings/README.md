# Recordings

Per-second detector output used by the server's always-on demo (`THEMIS_DEMO_REPLAY`).
Each row is `t, seat_id, state, person, belongings`: **yes/no facts only, no images**.
The videos they came from stay on the laptop (`videos/`, gitignored).

Make one from a clip, after calibrating `zones/proto.json`:

```powershell
python -m cv.run --mode local --source videos\s3_take1.mp4 --out recordings\s3_take1.csv
```

Seat IDs in the CSV must match the camera seats in `zones/`.
