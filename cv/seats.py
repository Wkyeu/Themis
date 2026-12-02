"""Seat regions from zone JSON, and assignment of detections to seats."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

from .detect import Detection


@dataclass
class SeatRegion:
    id: str
    poly: np.ndarray  # (N, 2) float32, convex, camera pixels

    def contains(self, x: float, y: float) -> bool:
        return cv2.pointPolygonTest(self.poly, (float(x), float(y)), False) >= 0

    def overlap_with_box(self, xyxy) -> float:
        """Fraction of the box's area that lies inside this seat polygon."""
        x1, y1, x2, y2 = xyxy
        area = max((x2 - x1) * (y2 - y1), 1e-6)
        box = np.array([[x1, y1], [x2, y1], [x2, y2], [x1, y2]], dtype=np.float32)
        inter, _ = cv2.intersectConvexConvex(self.poly, box)
        return float(inter) / area


def load_zone(path: str | Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def seat_regions(zone: dict, frame_size: tuple[int, int] | None = None) -> list[SeatRegion]:
    """Build regions for camera seats. If the zone was calibrated at a
    different resolution than frame_size (w, h), polygons are rescaled."""
    sx = sy = 1.0
    cam = zone.get("camera")
    if cam and frame_size:
        sx, sy = frame_size[0] / cam["width"], frame_size[1] / cam["height"]
    out = []
    for s in zone["seats"]:
        if s.get("source", "Live") not in ("Live", "Replay") or not s.get("polygon"):
            continue
        pts = np.array(s["polygon"], dtype=np.float32) * np.array([sx, sy], dtype=np.float32)
        hull = cv2.convexHull(pts).reshape(-1, 2).astype(np.float32)
        out.append(SeatRegion(s["id"], hull))
    return out


def assign(regions: list[SeatRegion], dets: list[Detection], person_min_overlap: float = 0.25) -> dict[str, tuple[bool, bool]]:
    """Per-seat raw facts for one frame: (person present, belongings present).

    A person counts for the single seat their box overlaps most (so someone
    leaning into a neighbour's region is not counted twice). Belongings count
    for the seat containing the box centre.
    """
    facts = {r.id: [False, False] for r in regions}
    for d in dets:
        if d.is_person:
            best, best_ov = None, 0.0
            for r in regions:
                ov = r.overlap_with_box(d.xyxy)
                if ov > best_ov:
                    best, best_ov = r, ov
            if best is not None and best_ov >= person_min_overlap:
                facts[best.id][0] = True
        elif d.is_belonging:
            cx, cy = (d.xyxy[0] + d.xyxy[2]) / 2, (d.xyxy[1] + d.xyxy[3]) / 2
            for r in regions:
                if r.contains(cx, cy):
                    facts[r.id][1] = True
                    break
    return {k: (v[0], v[1]) for k, v in facts.items()}
