"""Seat assignment geometry (needs opencv; skipped on server-only installs)."""
import pytest

cv2 = pytest.importorskip("cv2")

from cv.detect import Detection  # noqa: E402
from cv.seats import assign, seat_regions  # noqa: E402

ZONE = {
    "camera": {"width": 1000, "height": 500},
    "seats": [
        {"id": "A", "polygon": [[0, 100], [400, 100], [400, 500], [0, 500]]},
        {"id": "B", "polygon": [[500, 100], [1000, 100], [1000, 500], [500, 500]]},
        {"id": "SIM", "source": "Simulated"},
    ],
}


def test_person_counts_for_best_overlapping_seat_only():
    regions = seat_regions(ZONE)
    assert [r.id for r in regions] == ["A", "B"]
    # mostly over A, leaning into B
    facts = assign(regions, [Detection("person", 0.9, (100, 50, 560, 480))])
    assert facts == {"A": (True, False), "B": (False, False)}


def test_belongings_use_box_centre_and_small_overlap_person_ignored():
    regions = seat_regions(ZONE)
    dets = [Detection("backpack", 0.5, (600, 300, 700, 400)),
            Detection("person", 0.9, (380, 0, 520, 120))]  # passer-by between seats
    assert assign(regions, dets) == {"A": (False, False), "B": (False, True)}


def test_polygons_rescale_to_frame_size():
    regions = seat_regions(ZONE, frame_size=(500, 250))
    assert regions[0].poly[:, 0].max() == pytest.approx(200)
