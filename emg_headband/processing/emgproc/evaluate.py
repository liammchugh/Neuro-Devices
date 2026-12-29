"""Evaluate a labelled session: signal quality, activation, envelopes, features.

The questions it answers, in the order the pedal needs them:

1. Quality: rest noise per channel in the EMG band, mains line height,
   lead-off time, clipping.
2. Activation: for each gesture, how far each channel rises above rest (dB),
   and the crosstalk matrix (each row scaled to its strongest channel).
3. Envelopes, the continuous control signal: for each causal envelope, the
   delay behind the true muscle onset, ripple while resting and while holding,
   and how well it orders light < medium < strong effort.
4. Gestures, the discrete control: shrinkage-LDA on windowed features,
   cross-validated by repetition, with a confusion matrix, for several
   feature sets.

The true onset comes from a zero-phase (non-causal) 50 ms RMS envelope of the
whole session, so cue reaction time doesn't count as processing delay.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import signal

from . import features as F
from . import filters as flt
from .session import REST, Session

FEATURE_SETS = {
    "rms": ["rms"],
    "hudgins (mav wl zc ssc)": ["mav", "wl", "zc", "ssc"],
    "logvar": ["logvar"],
    "all": F.FEATURES,
}


@dataclass
class Report:
    synthetic: bool
    fs: float
    duration_s: float
    quality: dict = field(default_factory=dict)
    activation_db: dict = field(default_factory=dict)     # gesture -> [dB per channel]
    crosstalk: dict = field(default_factory=dict)         # gesture -> [fraction per channel]
    envelopes: list = field(default_factory=list)         # one dict per method
    classification: dict = field(default_factory=dict)    # feature set -> {acc, confusion, classes}
    best_channel: dict = field(default_factory=dict)      # gesture -> channel index


# ---------------------------------------------------------------- helpers
def _segments(sess: Session, skip_s: float = 0.4, tail_s: float = 0.1):
    """(gesture, level, rep, a, b) sample ranges inside each label, skipping the reaction time."""
    out = []
    for lab in sess.labels:
        a = int((lab["start"] + skip_s) * sess.fs)
        b = int((lab["end"] - tail_s) * sess.fs)
        if b > a:
            out.append((lab["gesture"], lab.get("level"), lab.get("rep", 0), a, b))
    return out


def _rest_mask(sess: Session, guard_s: float = 1.0) -> np.ndarray:
    """Samples at least guard_s away from any label (and past the filter start-up)."""
    m = np.ones(sess.n, bool)
    m[: int(2.0 * sess.fs)] = False
    g = int(guard_s * sess.fs)
    for lab in sess.labels:
        a, b = int(lab["start"] * sess.fs), int(lab["end"] * sess.fs)
        m[max(a - g // 4, 0):min(b + g, sess.n)] = False
    return m


def _true_onsets(emg: np.ndarray, sess: Session, rest: np.ndarray, k: float = 4.0):
    """Muscle onset per label from a zero-phase 50 ms RMS on the label's best channel."""
    w = int(0.05 * sess.fs)
    ker = np.ones(w) / w
    env = np.sqrt(np.maximum(signal.filtfilt(ker, [1.0], emg ** 2, axis=0), 0))
    mu, sd = env[rest].mean(axis=0), env[rest].std(axis=0)
    onsets = []
    for lab in sess.labels:
        a = int(lab["start"] * sess.fs)
        b = min(int((lab["end"] + 0.5) * sess.fs), sess.n)
        seg = env[a:b]
        ch = int(np.argmax(seg.mean(axis=0) - mu))
        above = np.nonzero(seg[:, ch] > mu[ch] + k * sd[ch])[0]
        onsets.append((a + above[0], ch) if above.size else (None, ch))
    return onsets


def _lda_fit(X, y, shrink=0.2):
    classes = sorted(set(y))
    mu = np.array([X[y == c].mean(axis=0) for c in classes])
    resid = np.vstack([X[y == c] - mu[i] for i, c in enumerate(classes)])
    cov = np.cov(resid, rowvar=False) if resid.shape[1] > 1 else np.atleast_2d(resid.var())
    cov = (1 - shrink) * cov + shrink * np.eye(cov.shape[0]) * np.trace(cov) / cov.shape[0]
    inv = np.linalg.pinv(cov)
    W = mu @ inv
    b = -0.5 * np.sum(W * mu, axis=1)
    return classes, W, b


def _lda_predict(model, X):
    classes, W, b = model
    return np.array(classes, dtype=object)[np.argmax(X @ W.T + b, axis=1)]


def _spearman(a, b):
    ra, rb = np.argsort(np.argsort(a)), np.argsort(np.argsort(b))
    return float(np.corrcoef(ra, rb)[0, 1]) if len(a) > 2 else float("nan")


# ---------------------------------------------------------------- main entry
def evaluate(sess: Session, mains: float | None = None, envelopes=None) -> tuple[Report, dict]:
    """Run every analysis. Returns (report, arrays for plotting)."""
    fs, nch = sess.fs, sess.nch
    mains = mains or float(sess.meta.get("mains", 60.0))
    rep = Report(synthetic=sess.synthetic, fs=fs, duration_s=sess.n / fs)

    emg = flt.run(flt.Preprocess(fs, nch, mains), sess.uv)
    rest = _rest_mask(sess)
    segs = _segments(sess)

    # 1. quality
    f, p = signal.welch(sess.uv[rest] - sess.uv[rest].mean(axis=0), fs=fs, nperseg=int(fs), axis=0)
    line = np.sqrt(p[np.argmin(np.abs(f - mains))] * (f[1] - f[0])) * np.sqrt(2)
    rep.quality = {
        "rest_rms_uv": emg[rest].std(axis=0).round(2).tolist(),
        "mains_line_uv_peak": line.round(1).tolist(),
        "dc_offset_mv": (sess.uv.mean(axis=0) / 1000).round(2).tolist(),
        "near_clip_fraction": (np.abs(sess.uv) > 0.95 * 400_000).mean(axis=0).round(4).tolist(),
        "leadoff_fraction": (float((sess.loff != 0).any(axis=1).mean())
                             if sess.loff is not None else None),
    }

    # 2. activation and crosstalk
    rest_rms = emg[rest].std(axis=0)
    for g in sess.gestures():
        rms = [np.sqrt(np.mean(emg[a:b] ** 2, axis=0)) for gg, _, _, a, b in segs if gg == g]
        m = np.mean(rms, axis=0)
        rep.activation_db[g] = (20 * np.log10(m / rest_rms)).round(1).tolist()
        rep.crosstalk[g] = (m / m.max()).round(2).tolist()
        rep.best_channel[g] = int(np.argmax(m))

    # 3. envelopes
    onsets = _true_onsets(emg, sess, rest)
    envs = {}
    for proc in envelopes or flt.default_envelopes(fs, nch):
        e = flt.run(proc, emg)
        envs[proc.name] = e
        mu, sd = e[rest].mean(axis=0), e[rest].std(axis=0)
        delays = []
        for (on, ch), lab in zip(onsets, sess.labels):
            if on is None:
                continue
            b = min(on + int(1.5 * fs), sess.n)
            hit = np.nonzero(e[on:b, ch] > mu[ch] + 4 * sd[ch])[0]
            if hit.size:
                delays.append(hit[0] / fs * 1000)
        hold_cv, level_means = [], {}
        for g, lv, _, a, b in segs:
            ch = rep.best_channel[g]
            s = e[a:b, ch]
            hold_cv.append(s.std() / max(s.mean(), 1e-9))
            level_means.setdefault(g, []).append((lv, s.mean()))
        order = {"light": 0, "medium": 1, "strong": 2}
        rho = [_spearman([order.get(lv, 1) for lv, _ in v], [m for _, m in v])
               for v in level_means.values() if len({lv for lv, _ in v}) > 1]
        snr = [20 * np.log10(np.mean([e[a:b, rep.best_channel[g]].mean() for gg, _, _, a, b in segs
                                      if gg == g]) / max(mu[rep.best_channel[g]], 1e-9))
               for g in sess.gestures()]
        rep.envelopes.append({
            "method": proc.name,
            "onset_delay_ms_median": float(np.median(delays)) if delays else None,
            "onset_delay_ms_p90": float(np.percentile(delays, 90)) if delays else None,
            "detected": f"{len(delays)}/{len(sess.labels)}",
            "rest_ripple_cv": float(np.mean(sd / np.maximum(mu, 1e-9))),
            "hold_ripple_cv": float(np.mean(hold_cv)) if hold_cv else None,
            "level_order_rho": float(np.nanmean(rho)) if rho else None,
            "active_vs_rest_db": float(np.mean(snr)) if snr else None,
        })

    # 4. classification (rest included as a class), CV by repetition
    lab_vec = sess.label_vector()
    rep_vec = np.full(sess.n, -1)
    for lab in sess.labels:
        a, b = int(lab["start"] * fs), int(lab["end"] * fs)
        rep_vec[a:b] = lab.get("rep", 0)
    reps = sorted({lab.get("rep", 0) for lab in sess.labels})
    for set_name, names in FEATURE_SETS.items():
        X, t_end, _ = F.feature_matrix(emg, fs, names=names)
        idx = np.minimum((t_end * fs).astype(int) - 1, sess.n - 1)
        y = lab_vec[idx]
        keep = (rest[idx] | (y != REST)) & (t_end > 2.0)
        # drop windows that start before the reaction time inside a label
        start_idx = np.maximum(idx - int(0.2 * fs), 0)
        keep &= (lab_vec[start_idx] == y)
        g = rep_vec[idx].copy()
        rest_ids = np.nonzero(g < 0)[0]
        if len(reps) > 1:                       # spread rest windows across folds by time
            g[rest_ids] = np.array(reps)[np.minimum((t_end[rest_ids] / rep.duration_s * len(reps)).astype(int),
                                                    len(reps) - 1)]
        X, y, g = X[keep], y[keep], g[keep]
        if len(set(y)) < 2 or len(reps) < 2:
            continue
        Xs = (X - X.mean(axis=0)) / (X.std(axis=0) + 1e-9)
        pred = np.empty(len(y), dtype=object)
        for r in reps:
            test = g == r
            if not test.any() or (~test).sum() == 0:
                continue
            model = _lda_fit(Xs[~test], y[~test])
            pred[test] = _lda_predict(model, Xs[test])
        ok = pred != None  # noqa: E711
        classes = sorted(set(y))
        conf = np.array([[np.sum((y[ok] == a) & (pred[ok] == b)) for b in classes] for a in classes])
        rep.classification[set_name] = {
            "accuracy": float(np.mean(pred[ok] == y[ok])),
            "balanced_accuracy": float(np.mean(np.diag(conf) / np.maximum(conf.sum(axis=1), 1))),
            "classes": classes, "confusion": conf.tolist(), "windows": int(ok.sum()),
        }

    arrays = {"emg": emg, "envelopes": envs, "rest": rest, "onsets": onsets}
    return rep, arrays
