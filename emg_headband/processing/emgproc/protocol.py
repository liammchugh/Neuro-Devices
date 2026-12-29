"""Gesture protocol shared by the recorder and the synthetic generator.

Default: each gesture at three effort levels, repeated, in a shuffled order,
with rest between. The recorder shows the cue; the labels record when the cue
was on screen. People react about 0.2-0.4 s after a cue, so evaluate.py finds
the real muscle onset from the data instead of trusting the cue time.
"""
from __future__ import annotations

import random

# Forehead layout of the Rev A flex: CH1 frontalis, CH2 corrugator, CH3 temporalis.
GESTURES = {
    "brow": "Raise your eyebrows",
    "frown": "Frown (pull brows together)",
    "jaw": "Clench your jaw",
}
LEVELS = ["light", "medium", "strong"]


def make_protocol(gestures=None, levels=None, reps: int = 3, hold_s: float = 2.0,
                  rest_s: float = 3.0, lead_s: float = 5.0, seed: int = 0) -> list[dict]:
    """Return labels [{start, end, gesture, level, rep}] in seconds, plus a final rest."""
    gestures = list(gestures or GESTURES)
    levels = list(levels or LEVELS)
    trials = [(g, lv, r) for r in range(reps) for g in gestures for lv in levels]
    rng = random.Random(seed)
    rng.shuffle(trials)
    t, out = lead_s, []
    for g, lv, r in trials:
        out.append({"start": round(t, 3), "end": round(t + hold_s, 3), "gesture": g,
                    "level": lv, "rep": r})
        t += hold_s + rest_s + rng.uniform(-0.5, 0.5)   # jitter so rhythm can't be anticipated
    return out


def protocol_length(labels: list[dict], tail_s: float = 3.0) -> float:
    return (labels[-1]["end"] if labels else 0.0) + tail_s
