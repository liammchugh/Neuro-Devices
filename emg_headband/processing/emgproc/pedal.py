"""PROTOTYPE: from gesture decisions plus envelopes to pedal parameter values.

This is a first sketch so the whole chain can be seen end to end. Nothing here
is tuned on real data, and which gesture drives which effect parameter is
not decided yet.

Per decision step (one feature window, 50 ms):
1. The classifier names a gesture, or rest.
2. Debounce: a gesture has to win `hold` steps in a row before it takes
   control (this stops one bad window from moving the pedal).
3. The controlling gesture's parameter follows that gesture's envelope on its
   best channel, scaled 0-1 between its rest level and full effort.
   All other parameters fall back toward 0.
4. Attack and release smoothing, so the effect changes smoothly.
"""
from __future__ import annotations

import numpy as np

from .session import REST


class GatedMapper:
    def __init__(self, gestures, best_channel: dict, rest_level: np.ndarray, full_level: np.ndarray,
                 hop_s: float = 0.05, hold: int = 3, attack_s: float = 0.08, release_s: float = 0.4):
        self.gestures = list(gestures)
        self.best = best_channel
        self.rest, self.full = rest_level, full_level
        self.hold = hold
        self.a_up = 1 - np.exp(-hop_s / attack_s)
        self.a_dn = 1 - np.exp(-hop_s / release_s)
        self.value = np.zeros(len(self.gestures))
        self.active = REST
        self._cand, self._count = REST, 0

    def step(self, predicted: str, envelope: np.ndarray) -> tuple[str, np.ndarray]:
        """predicted: class name for this window; envelope: (nch,) latest envelope values."""
        if predicted == self._cand:
            self._count += 1
        else:
            self._cand, self._count = predicted, 1
        if self._count >= self.hold:
            self.active = self._cand
        target = np.zeros(len(self.gestures))
        if self.active in self.gestures:
            i = self.gestures.index(self.active)
            ch = self.best[self.active]
            target[i] = np.clip((envelope[ch] - self.rest[ch]) / (self.full[ch] - self.rest[ch]), 0, 1)
        rate = np.where(target > self.value, self.a_up, self.a_dn)
        self.value += rate * (target - self.value)
        return self.active, self.value.copy()
