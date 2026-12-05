"""Open a camera, a video file, or a folder of images (e.g. a dataset sequence)
behind the same cv2.VideoCapture-style interface."""
from __future__ import annotations

from pathlib import Path

import cv2

IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".bmp"}


class FolderCapture:
    """Reads a folder of images in filename order as if it were a video.

    Image datasets carry no frame rate, so pass the rate they were captured at
    (check the dataset's documentation); timers depend on it.
    """

    def __init__(self, folder: str | Path, fps: float):
        self.files = sorted(p for p in Path(folder).iterdir() if p.suffix.lower() in IMAGE_EXTS)
        self.fps = float(fps)
        self.pos = 0
        self._size = (0, 0)
        if self.files:
            first = cv2.imread(str(self.files[0]))
            if first is not None:
                self._size = (first.shape[1], first.shape[0])

    def isOpened(self) -> bool:
        return bool(self.files) and self._size != (0, 0)

    def grab(self) -> bool:
        if self.pos >= len(self.files):
            return False
        self.pos += 1
        return True

    def read(self):
        if self.pos >= len(self.files):
            return False, None
        img = cv2.imread(str(self.files[self.pos]))
        self.pos += 1
        return img is not None, img

    def get(self, prop):
        return {
            cv2.CAP_PROP_FPS: self.fps,
            cv2.CAP_PROP_FRAME_WIDTH: self._size[0],
            cv2.CAP_PROP_FRAME_HEIGHT: self._size[1],
            cv2.CAP_PROP_FRAME_COUNT: len(self.files),
            cv2.CAP_PROP_POS_FRAMES: self.pos,
        }.get(prop, 0.0)

    def set(self, prop, value) -> bool:
        if prop == cv2.CAP_PROP_POS_FRAMES:
            self.pos = max(0, min(int(value), len(self.files)))
        elif prop == cv2.CAP_PROP_POS_MSEC:
            self.pos = max(0, min(int(value / 1000 * self.fps), len(self.files)))
        else:
            return False
        return True

    def release(self) -> None:
        pass


def open_source(source: str, fps: float | None = None):
    """Camera index ("0"), video file, or image folder (needs fps)."""
    if source.isdigit():
        return cv2.VideoCapture(int(source))
    p = Path(source)
    if p.is_dir():
        if not fps:
            raise SystemExit(f"{source} is a folder of images: pass --fps (the rate the frames were captured at)")
        cap = FolderCapture(p, fps)
        if not cap.isOpened():
            raise SystemExit(f"no readable images ({', '.join(sorted(IMAGE_EXTS))}) in {source}")
        print(f"[source] {len(cap.files)} images in {p.name} at {fps:g} fps = {len(cap.files) / fps:.0f} s")
        return cap
    return cv2.VideoCapture(str(p))
