"""Majority-vote smoothing over a short time window.

Per-frame detections flicker (a person bends over, a bag is briefly occluded).
The smoother turns a noisy stream of booleans into a stable one so a single
missed frame never changes a seat's state.

The window is measured in real seconds and is NOT divided by time_scale:
it compensates for detector noise, which does not speed up in demos.
"""
from collections import deque


class Smoother:
    def __init__(self, window_s: float = 2.0, initial: bool = False):
        self.window_s = window_s
        self._samples: deque[tuple[float, bool]] = deque()
        self.value = initial

    def update(self, t: float, raw: bool) -> bool:
        self._samples.append((t, bool(raw)))
        cutoff = t - self.window_s
        while self._samples and self._samples[0][0] < cutoff:
            self._samples.popleft()
        n = len(self._samples)
        yes = sum(1 for _, v in self._samples if v)
        if yes * 2 > n:
            self.value = True
        elif yes * 2 < n:
            self.value = False
        # exact tie: keep the previous value (hysteresis)
        return self.value
