"""Windowed EMG features (Hudgins set plus spectral and log-variance).

Input is band-passed EMG (Preprocess output), shape (n, ch). Windows are
causal: each feature row describes the win_s seconds ending at its time.
"""
from __future__ import annotations

import numpy as np

FEATURES = ["rms", "mav", "wl", "zc", "ssc", "logvar", "mnf", "mdf"]


def windows(n: int, fs: float, win_s: float = 0.2, hop_s: float = 0.05):
    w, h = int(win_s * fs), int(hop_s * fs)
    starts = np.arange(0, n - w + 1, h)
    return starts, w


def window_features(x: np.ndarray, fs: float, thresh_uv: float = 2.0) -> dict[str, np.ndarray]:
    """Features of one window x (w, ch). thresh_uv gates ZC/SSC against noise."""
    d = np.diff(x, axis=0)
    out = {
        "rms": np.sqrt(np.mean(x ** 2, axis=0)),
        "mav": np.mean(np.abs(x), axis=0),
        "wl": np.sum(np.abs(d), axis=0) / x.shape[0],
        "zc": np.mean((x[:-1] * x[1:] < 0) & (np.abs(d) > thresh_uv), axis=0),
        "ssc": np.mean((d[:-1] * d[1:] < 0) &
                       ((np.abs(d[:-1]) > thresh_uv) | (np.abs(d[1:]) > thresh_uv)), axis=0),
        "logvar": np.log(np.var(x, axis=0) + 1e-6),
    }
    spec = np.abs(np.fft.rfft(x * np.hanning(x.shape[0])[:, None], axis=0)) ** 2
    f = np.fft.rfftfreq(x.shape[0], 1 / fs)
    p = spec.sum(axis=0) + 1e-12
    out["mnf"] = (f[:, None] * spec).sum(axis=0) / p
    cum = np.cumsum(spec, axis=0) / p
    out["mdf"] = f[np.argmax(cum >= 0.5, axis=0)]
    return out


def feature_matrix(x: np.ndarray, fs: float, win_s: float = 0.2, hop_s: float = 0.05,
                   names: list[str] | None = None):
    """Returns (F, t_end, columns): F is (n_windows, n_features * ch)."""
    names = names or FEATURES
    starts, w = windows(x.shape[0], fs, win_s, hop_s)
    rows = []
    for s in starts:
        feats = window_features(x[s:s + w], fs)
        rows.append(np.concatenate([feats[k] for k in names]))
    cols = [f"{k}_ch{c + 1}" for k in names for c in range(x.shape[1])]
    return np.array(rows), (starts + w) / fs, cols
