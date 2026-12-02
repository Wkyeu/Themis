"""Pretrained YOLO wrapper. Returns class names and boxes only: no identity,
no faces, no tracking across frames."""
from __future__ import annotations

from dataclasses import dataclass

PERSON = "person"
# COCO classes that count as "belongings holding a seat". Confirm on your own
# footage in the Day 1 spike and trim or extend here.
BELONGINGS = {
    "backpack", "handbag", "suitcase", "umbrella",
    "laptop", "book", "cell phone", "keyboard", "mouse",
    "bottle", "cup",
}
# Small items are detected with lower confidence than people.
DEFAULT_CONF = {PERSON: 0.40}
BELONGINGS_CONF = 0.25


@dataclass
class Detection:
    cls: str
    conf: float
    xyxy: tuple[float, float, float, float]

    @property
    def is_person(self) -> bool:
        return self.cls == PERSON

    @property
    def is_belonging(self) -> bool:
        return self.cls in BELONGINGS


class Detector:
    def __init__(self, model: str = "yolo11n.pt", imgsz: int = 640, device: str | None = None,
                 person_conf: float = DEFAULT_CONF[PERSON], belongings_conf: float = BELONGINGS_CONF):
        from ultralytics import YOLO  # imported lazily so the server never needs it
        self.model = YOLO(model)
        self.imgsz = imgsz
        self.device = device
        self.person_conf = person_conf
        self.belongings_conf = belongings_conf
        names = self.model.names
        wanted = {PERSON} | BELONGINGS
        self.class_ids = [i for i, n in names.items() if n in wanted]
        missing = wanted - set(names.values())
        if missing:
            print(f"[detect] model has no classes: {sorted(missing)}")

    def __call__(self, frame) -> list[Detection]:
        res = self.model.predict(frame, imgsz=self.imgsz, conf=min(self.person_conf, self.belongings_conf),
                                 classes=self.class_ids, device=self.device, verbose=False)[0]
        out = []
        names = res.names
        for box, c, k in zip(res.boxes.xyxy.tolist(), res.boxes.conf.tolist(), res.boxes.cls.tolist()):
            name = names[int(k)]
            need = self.person_conf if name == PERSON else self.belongings_conf
            if c >= need:
                out.append(Detection(name, float(c), tuple(box)))
        return out
