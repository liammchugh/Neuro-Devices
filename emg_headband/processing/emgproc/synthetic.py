"""SYNTHETIC EMG for testing the pipeline. Not a recording.

Makes a session that follows the gesture protocol, with:
- 1 µVrms white amplifier noise and mains hum at 60 Hz and harmonics,
- electrode DC offset (up to ±30 mV) and slow drift,
- each gesture as band-limited noise (most power 50-150 Hz) whose RMS
  follows the effort level, mixed into the channels by a made-up crosstalk
  matrix, with a 0.3 s simulated reaction delay after the cue.

Every file it writes has "synthetic": true in its metadata, and evaluate.py
prints SYNTHETIC on the report. Numbers from it only show that the code works.
"""
from __future__ import annotations

import numpy as np
from scipy import signal

from .protocol import make_protocol, protocol_length
from .session import Session

# rows: gesture, columns: channel gain (made up; real crosstalk comes from recordings)
MIX = {"brow": [1.0, 0.35, 0.10], "frown": [0.40, 1.0, 0.15], "jaw": [0.15, 0.20, 1.0]}
LEVEL_UV = {"light": 40.0, "medium": 120.0, "strong": 300.0}


def make_session(seed: int = 0, fs: float = 4000.0, reps: int = 3, mains: float = 60.0,
                 reaction_s: float = 0.3, hum_uv: float = 15.0) -> Session:
    rng = np.random.default_rng(seed)
    labels = make_protocol(reps=reps, seed=seed)
    n = int(protocol_length(labels) * fs)
    t = np.arange(n) / fs
    nch = 3

    x = rng.normal(0, 1.0, (n, nch))                                       # amplifier noise
    for k in range(1, 6):                                                  # mains hum
        x += (hum_uv / k) * np.sin(2 * np.pi * mains * k * t[:, None] + rng.uniform(0, 6.3, nch))
    drift = signal.sosfilt(signal.butter(1, 0.3, fs=fs, output="sos"), rng.normal(0, 400, (n, nch)), axis=0)
    x += drift
    x += rng.uniform(-30_000, 30_000, nch)                                  # electrode DC offset, ±30 mV

    emg_shape = signal.butter(2, [50, 150], btype="bandpass", fs=fs, output="sos")
    src = signal.sosfilt(emg_shape, rng.normal(0, 1, (n, len(MIX))), axis=0)
    src /= src.std(axis=0)
    gains = np.zeros((n, len(MIX)))
    names = list(MIX)
    ramp = int(0.08 * fs)
    for lab in labels:
        a = int((lab["start"] + reaction_s) * fs)
        b = min(int((lab["end"] + reaction_s * 0.5) * fs), n)
        g = LEVEL_UV[lab["level"]] * rng.uniform(0.85, 1.15)
        env = np.full(b - a, g)
        env[:ramp] *= np.linspace(0, 1, ramp)
        env[-ramp:] *= np.linspace(1, 0, ramp)
        gains[a:b, names.index(lab["gesture"])] = env
    mix = np.array([MIX[g] for g in names])                                # (gesture, ch)
    x += (src * gains) @ mix

    meta = {"synthetic": True, "mains": mains, "source": "emgproc.synthetic",
            "seed": seed, "reaction_s": reaction_s,
            "placement": "synthetic: ch1 frontalis, ch2 corrugator, ch3 temporalis",
            "note": "SYNTHETIC DATA, NOT A RECORDING"}
    return Session(uv=x, fs=fs, labels=labels, meta=meta,
                   loff=np.zeros((n, 2), dtype=np.uint8))
