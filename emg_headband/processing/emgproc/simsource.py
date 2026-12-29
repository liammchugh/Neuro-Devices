"""SYNTHETIC real-time board: a stand-in for stream.Stream with no hardware.

It produces 4 kSPS, 3-channel "EMG" in real time, with the same interface as
Stream (fs, nch, header, read(), samples, missing, bad, close()), so the
recorder and the live view run unchanged with --sim.

The simulated wearer does whatever set_intent(gesture, level) says, after a
reaction delay, with a smooth rise and fall. The recorder calls set_intent
from its cues, and the live view from key presses. The signal model is the one
in synthetic.py: amplifier noise, mains hum, electrode drift, and per-gesture
band-limited muscle noise mixed into the channels by a made-up crosstalk matrix.

Everything recorded from it is marked "synthetic": true.
"""
from __future__ import annotations

import threading
import time

import numpy as np
from scipy import signal

from .synthetic import LEVEL_UV, MIX


class _Port:
    port = "SYNTHETIC"


class SimStream:
    synthetic = True

    def __init__(self, fs: float = 4000.0, mains: float = 60.0, reaction_s: float = 0.3,
                 hum_uv: float = 15.0, seed: int | None = None, block: int = 100):
        self.fs, self.nch, self.mains = fs, 3, mains
        self.header = {"fs": str(int(fs)), "gain": "6", "nch": "3", "uv_per_lsb": "0.04768",
                       "source": "SYNTHETIC"}
        self.uv_per_lsb = 0.04768
        self.ser = _Port()
        self.rng = np.random.default_rng(seed)
        self.reaction = int(reaction_s * fs)
        self.hum_uv = hum_uv
        self.block = block
        self.names = list(MIX)
        self.mix = np.array([MIX[g] for g in self.names])          # (gesture, ch)
        self._emg_sos = signal.butter(2, [50, 150], btype="bandpass", fs=fs, output="sos")
        self._emg_zi = np.zeros((self._emg_sos.shape[0], 2, len(self.names)))
        self._drift_sos = signal.butter(1, 0.3, fs=fs, output="sos")
        self._drift_zi = np.zeros((1, 2, self.nch))
        self._phase = self.rng.uniform(0, 6.3, (5, self.nch))
        self._dc = self.rng.uniform(-30_000, 30_000, self.nch)       # electrode DC offset, µV
        self._gain = np.zeros(len(self.names))                       # current muscle level, µV
        self._tau = 0.04 * fs                                        # 40 ms rise/fall
        self._queue: list[tuple[int, np.ndarray]] = []               # (sample due, target gains)
        self._target = np.zeros(len(self.names))
        probe = signal.sosfilt(self._emg_sos, np.random.default_rng(0).normal(0, 1, 200_000))
        self._src_scale = 1.0 / probe[20_000:].std()                 # unit-RMS muscle source
        self.samples = 0
        self.missing = 0
        self.bad = 0
        self._chunks: list[np.ndarray] = []
        self._lock = threading.Lock()
        self._run = True
        self._t = threading.Thread(target=self._loop, daemon=True)
        self._t.start()

    # ------------------------------------------------------------ control
    def set_intent(self, gesture: str | None, level: str = "medium", strength: float | None = None):
        """Ask the simulated wearer to do gesture at level (None = relax), after the reaction delay."""
        tgt = np.zeros(len(self.names))
        if gesture in self.names:
            uv = strength if strength is not None else LEVEL_UV.get(level, 120.0)
            tgt[self.names.index(gesture)] = uv * self.rng.uniform(0.85, 1.15)
        with self._lock:
            self._queue.append((self.samples + self.reaction, tgt))

    def cmd(self, c: str, wait: float = 0.0) -> str:     # firmware commands are ignored
        return ""

    # ------------------------------------------------------------ generator
    def _generate(self, n: int) -> np.ndarray:
        t = (self.samples + np.arange(n)) / self.fs
        x = self.rng.normal(0, 1.0, (n, self.nch))
        for k in range(1, 6):
            x += (self.hum_uv / k) * np.sin(2 * np.pi * self.mains * k * t[:, None] + self._phase[k - 1])
        d, self._drift_zi = signal.sosfilt(self._drift_sos, self.rng.normal(0, 400, (n, self.nch)),
                                           axis=0, zi=self._drift_zi)
        x += d + self._dc
        src, self._emg_zi = signal.sosfilt(self._emg_sos, self.rng.normal(0, 1, (n, len(self.names))),
                                           axis=0, zi=self._emg_zi)
        src *= self._src_scale
        # targets that fall due inside this block take effect at their sample
        gains = np.empty((n, len(self.names)))
        with self._lock:
            q = sorted(self._queue, key=lambda e: e[0])
            self._queue = []
        a = 1.0 / self._tau
        for i in range(n):
            while q and q[0][0] <= self.samples + i:
                self._target = q.pop(0)[1]
            self._gain += a * (self._target - self._gain)
            gains[i] = self._gain
        if q:
            with self._lock:
                self._queue = q + self._queue
        return x + (src * gains) @ self.mix

    def _loop(self):
        t0 = time.perf_counter()
        while self._run:
            due = int((time.perf_counter() - t0) * self.fs)
            if due - self.samples >= self.block:
                n = due - self.samples
                uv = self._generate(n)
                with self._lock:
                    self._chunks.append(uv)
                    self.samples += n
            else:
                time.sleep(self.block / self.fs / 2)

    def read(self):
        with self._lock:
            chunks, self._chunks = self._chunks, []
        if not chunks:
            return np.zeros((0, self.nch)), np.zeros((0, 2), np.uint8)
        uv = np.vstack(chunks)
        return uv, np.zeros((len(uv), 2), np.uint8)

    def close(self):
        self._run = False
        self._t.join(timeout=1)
