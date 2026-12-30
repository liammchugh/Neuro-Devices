"""Causal filters and activation envelopes.

Everything here is causal (sample-by-sample, no look-ahead), so what you
measure offline is what a pedal would get live. Zero-phase versions are
only used as a latency reference in evaluate.py.

Each envelope method is a small class with process(block) -> block that keeps
state between calls, so the same object works on a whole file or on live
blocks from the board.
"""
from __future__ import annotations

import numpy as np
from scipy import signal


class SOS:
    """Stateful second-order-sections filter, per channel."""

    def __init__(self, sos: np.ndarray, nch: int):
        self.sos = sos
        self.zi = np.zeros((sos.shape[0], 2, nch))

    def process(self, x: np.ndarray) -> np.ndarray:
        y, self.zi = signal.sosfilt(self.sos, x, axis=0, zi=self.zi)
        return y


def bandpass_sos(fs: float, lo: float = 20.0, hi: float = 450.0, order: int = 4) -> np.ndarray:
    return signal.butter(order, [lo, hi], btype="bandpass", fs=fs, output="sos")


def notch_sos(fs: float, mains: float = 60.0, harmonics: int = 7, q: float = 30.0) -> np.ndarray:
    """IIR notches at mains and its harmonics below fs/2 (and below 500 Hz)."""
    sections = []
    for k in range(1, harmonics + 1):
        f0 = mains * k
        if f0 >= min(fs / 2 * 0.95, 500):
            break
        b, a = signal.iirnotch(f0, q, fs=fs)
        sections.append(signal.tf2sos(b, a))
    return np.vstack(sections) if sections else np.zeros((0, 6))


def lowpass_sos(fs: float, fc: float, order: int = 2) -> np.ndarray:
    return signal.butter(order, fc, btype="lowpass", fs=fs, output="sos")


class Preprocess:
    """Band-pass 20-450 Hz plus mains notches: the common front end for every envelope."""

    def __init__(self, fs: float, nch: int, mains: float = 60.0, lo: float = 20.0, hi: float = 450.0):
        sos = np.vstack([bandpass_sos(fs, lo, hi), notch_sos(fs, mains)])
        self.f = SOS(sos, nch)

    def process(self, x: np.ndarray) -> np.ndarray:
        return self.f.process(x)


class RectLP:
    """Full-wave rectify then low-pass. The classic linear envelope."""

    def __init__(self, fs: float, nch: int, fc: float = 5.0, order: int = 2):
        self.name = f"rect+LP{fc:g}Hz"
        self.f = SOS(lowpass_sos(fs, fc, order), nch)

    def process(self, x: np.ndarray) -> np.ndarray:
        return self.f.process(np.abs(x))


class MovingRMS:
    """Root of a moving mean of squares over win_s seconds (causal boxcar)."""

    def __init__(self, fs: float, nch: int, win_s: float = 0.1):
        self.name = f"RMS{win_s * 1000:g}ms"
        self.n = max(int(win_s * fs), 1)
        self.tail = np.zeros((self.n, nch))   # last n squared samples

    def process(self, x: np.ndarray) -> np.ndarray:
        ext = np.vstack([self.tail, x * x])
        c = np.vstack([np.zeros((1, ext.shape[1])), np.cumsum(ext, axis=0)])
        m = x.shape[0]
        s = c[self.n + 1:self.n + 1 + m] - c[1:1 + m]   # sum of the n samples ending at each i
        self.tail = ext[-self.n:]
        return np.sqrt(np.maximum(s / self.n, 0.0))


class TKEO:
    """Teager-Kaiser energy operator, then rectify and low-pass.

    TKEO sharpens onsets of motor-unit bursts against background noise, so it
    tends to detect activation earlier than the plain linear envelope.
    Output is in µV-like units (sqrt of the smoothed energy).
    """

    def __init__(self, fs: float, nch: int, fc: float = 5.0):
        self.name = f"TKEO+LP{fc:g}Hz"
        self.prev = np.zeros((2, nch))
        self.f = SOS(lowpass_sos(fs, fc), nch)

    def process(self, x: np.ndarray) -> np.ndarray:
        ext = np.vstack([self.prev, x])
        # psi[n] = x[n-1]^2 - x[n] x[n-2], centred one sample late to stay causal
        psi = ext[1:-1] ** 2 - ext[2:] * ext[:-2]
        self.prev = ext[-2:]
        return np.sqrt(np.maximum(self.f.process(np.abs(psi)), 0.0))


def default_envelopes(fs: float, nch: int) -> list:
    """The envelope variants evaluate.py compares by default."""
    return [
        RectLP(fs, nch, 3.0),
        RectLP(fs, nch, 5.0),
        RectLP(fs, nch, 10.0),
        MovingRMS(fs, nch, 0.05),
        MovingRMS(fs, nch, 0.15),
        TKEO(fs, nch, 5.0),
    ]


def run(proc, x: np.ndarray, block: int = 256) -> np.ndarray:
    """Feed x through a stateful processor in blocks, as a live stream would."""
    return np.vstack([proc.process(x[i:i + block]) for i in range(0, x.shape[0], block)])
