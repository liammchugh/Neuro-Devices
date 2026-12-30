#!/usr/bin/env python3
"""Step-by-step figures of the processing chain, from raw samples to a pedal value.

    python tools/walkthrough.py                     # SYNTHETIC session (default)
    python tools/walkthrough.py data/<stem>         # a real recording, once you have one
    python tools/walkthrough.py --out docs/walkthrough

Writes one PNG per stage (01_raw.png ... 07_pedal.png) and prints what each
stage does, with the numbers for this session. PIPELINE.md explains the stages.
"""
import argparse
import sys
from pathlib import Path

import numpy as np
from scipy import signal

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from emgproc import features as F  # noqa: E402
from emgproc import filters as flt  # noqa: E402
from emgproc import load  # noqa: E402
from emgproc.evaluate import _lda_fit, _lda_predict, _rest_mask  # noqa: E402
from emgproc.pedal import GatedMapper  # noqa: E402
from emgproc.session import REST  # noqa: E402
from emgproc.synthetic import make_session  # noqa: E402

COL = {"brow": "tab:blue", "frown": "tab:orange", "jaw": "tab:green", REST: "0.7"}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", nargs="?")
    ap.add_argument("--out", default="reports/walkthrough")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()

    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    sess = load(a.session) if a.session else make_session(seed=a.seed)
    fs, nch = sess.fs, sess.nch
    tag = "  [SYNTHETIC]" if sess.synthetic else ""
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    t = np.arange(sess.n) / fs
    gestures = sess.gestures()

    def save(fig, name, text):
        fig.tight_layout()
        fig.savefig(out / name, dpi=100)
        plt.close(fig)
        print(f"\n{name}\n  " + "\n  ".join(text))

    def shade(ax, lo=None, hi=None):
        for lab in sess.labels:
            if (lo is None or lab["end"] > lo) and (hi is None or lab["start"] < hi):
                ax.axvspan(lab["start"], lab["end"], color=COL.get(lab["gesture"], "0.8"), alpha=0.15, lw=0)

    # a window with one of each gesture
    lab0 = sess.labels[0]
    w0, w1 = max(lab0["start"] - 2, 2.5), lab0["start"] + 12
    win = (t >= w0) & (t < w1)

    # ---- 1. raw
    fig, axes = plt.subplots(nch + 1, 1, figsize=(12, 9))
    for k in range(nch):
        axes[k].plot(t[win], sess.uv[win, k] / 1000, lw=0.4, color="k")
        shade(axes[k], w0, w1)
        axes[k].set_ylabel(f"CH{k + 1} mV")
    f, p = signal.welch(sess.uv[int(2 * fs):], fs=fs, nperseg=int(fs), axis=0)
    axes[-1].semilogy(f, np.sqrt(p), lw=0.7)
    axes[-1].set(xlim=(0, 600), xlabel="Hz", ylabel="µV/√Hz", title="spectrum of the raw signal")
    axes[0].set_title("1. Raw samples as they leave the ADS1298 (mV)" + tag)
    save(fig, "01_raw.png", [
        f"{fs:.0f} samples/s per channel, 24-bit, ±400 mV range at gain 6.",
        f"DC offset {np.round(sess.uv.mean(axis=0) / 1000, 1)} mV and slow drift dominate; "
        "the muscle activity is the fuzz on top.",
        "The spectrum shows mains hum lines (60 Hz and harmonics) above a broad muscle hump."])

    # ---- 2. band-pass + notch
    emg = flt.run(flt.Preprocess(fs, nch, float(sess.meta.get("mains", 60))), sess.uv)
    fig, axes = plt.subplots(nch + 1, 1, figsize=(12, 9))
    for k in range(nch):
        axes[k].plot(t[win], emg[win, k], lw=0.4, color="k")
        shade(axes[k], w0, w1)
        axes[k].set_ylabel(f"CH{k + 1} µV")
    f2, p2 = signal.welch(emg[int(2 * fs):], fs=fs, nperseg=int(fs), axis=0)
    axes[-1].semilogy(f, np.sqrt(p[:, 0]), lw=0.6, color="0.6", label="raw CH1")
    axes[-1].semilogy(f2, np.sqrt(p2[:, 0]), lw=0.8, color="k", label="filtered CH1")
    axes[-1].set(xlim=(0, 600), xlabel="Hz", ylabel="µV/√Hz")
    axes[-1].legend()
    axes[0].set_title("2. Band-pass 20-450 Hz + mains notches (causal)" + tag)
    rest = _rest_mask(sess)
    save(fig, "02_filtered.png", [
        "4th-order Butterworth band-pass 20-450 Hz removes DC, drift, motion and eye movements "
        "(below 20 Hz) and high-frequency noise (above 450 Hz).",
        "IIR notches at 60, 120, 180 ... Hz remove mains hum.",
        f"Rest noise left: {np.round(emg[rest].std(axis=0), 2)} µVrms per channel. "
        "Muscle bursts now stand out clearly."])

    # ---- 3. envelopes
    a1 = int((lab0["start"] - 0.5) * fs)
    b1 = int((lab0["end"] + 1.0) * fs)
    envs = [flt.RectLP(fs, nch, 5.0), flt.MovingRMS(fs, nch, 0.15), flt.TKEO(fs, nch, 5.0)]
    env_out = {e.name: flt.run(e, emg) for e in envs}
    ch = int(np.argmax(np.abs(emg[a1:b1]).mean(axis=0)))
    fig, axes = plt.subplots(3, 1, sharex=True, figsize=(12, 8))
    tt = t[a1:b1]
    axes[0].plot(tt, emg[a1:b1, ch], lw=0.4, color="k"); axes[0].set_ylabel("filtered µV")
    axes[1].plot(tt, np.abs(emg[a1:b1, ch]), lw=0.4, color="0.4"); axes[1].set_ylabel("|filtered| µV")
    for name, e in env_out.items():
        axes[2].plot(tt, e[a1:b1, ch], lw=1.3, label=name)
    axes[2].set_ylabel("envelope"); axes[2].legend(); axes[2].set_xlabel("s")
    for ax in axes:
        ax.axvspan(lab0["start"], lab0["end"], color=COL.get(lab0["gesture"]), alpha=0.12, lw=0)
    axes[0].set_title(f"3. From oscillation to effort: CH{ch + 1}, one '{lab0['gesture']}' "
                      f"({lab0['level']})" + tag)
    save(fig, "03_envelope.png", [
        "EMG is a zero-mean oscillation; its size, not its sign, carries effort.",
        "Rectify (absolute value) then smooth = linear envelope. Moving RMS and TKEO are alternatives.",
        "Smoother means steadier but later. That trade-off is the main tuning knob for "
        "continuous pedal control (see report.md section 3).",
        "The shaded band is the cue; the muscle starts about 0.3 s later (reaction time)."])

    # ---- 4. channels and crosstalk
    env = env_out["RMS150ms"]
    lab_vec = sess.label_vector()
    sub = slice(int(2 * fs), None, int(fs // 50))
    fig, axes = plt.subplots(1, 3, figsize=(14, 4.5))
    pairs = [(0, 1), (0, 2), (1, 2)]
    for ax, (i, j) in zip(axes, pairs):
        for g in [REST] + gestures:
            m = lab_vec[sub] == g
            ax.scatter(env[sub][m, i], env[sub][m, j], s=3, alpha=0.4, color=COL.get(g, "k"), label=g)
        ax.set(xlabel=f"CH{i + 1} envelope µV", ylabel=f"CH{j + 1} envelope µV", xscale="log", yscale="log")
    axes[0].legend(markerscale=4)
    fig.suptitle("4. Each gesture lights up the channels in its own proportions (crosstalk)" + tag)
    xt = {}
    for g in gestures:
        m = (lab_vec == g)
        v = env[m].mean(axis=0)
        xt[g] = np.round(v / v.max(), 2)
    save(fig, "04_channels.png", [
        "Each muscle reaches every electrode a little: a brow raise shows on CH2 and CH3 as well as CH1.",
        "Crosstalk per gesture (each row scaled to its strongest channel): "
        + "; ".join(f"{g} {xt[g]}" for g in gestures),
        "Because the proportions differ, the gestures separate as directions in channel space. "
        "This is what lets a classifier isolate them even with crosstalk.",
        "Nothing unmixes the channels yet (no ICA / NMF). The classifier just uses the pattern."])

    # ---- 5. features
    X, t_end, cols = F.feature_matrix(emg, fs, names=["logvar", "wl", "mnf"])
    idx = np.minimum((t_end * fs).astype(int) - 1, sess.n - 1)
    y = lab_vec[idx]
    fig, axes = plt.subplots(1, 2, figsize=(13, 4.8))
    wsel = (t_end > w0) & (t_end < w1)
    for k in range(nch):
        axes[0].plot(t_end[wsel], X[wsel, k], lw=1, label=f"log-var CH{k + 1}")
    shade(axes[0], w0, w1)
    axes[0].set(xlabel="s", ylabel="log variance", title="features over time (200 ms windows, 50 ms hop)")
    axes[0].legend(fontsize=8)
    ci, cj = cols.index("logvar_ch1"), cols.index("logvar_ch3")
    for g in [REST] + gestures:
        m = (y == g) & (t_end > 2)
        axes[1].scatter(X[m, ci], X[m, cj], s=4, alpha=0.4, color=COL.get(g, "k"), label=g)
    axes[1].set(xlabel="log-var CH1", ylabel="log-var CH3", title="two features, every window")
    axes[1].legend(markerscale=4)
    fig.suptitle("5. Features: a few numbers per window per channel" + tag)
    save(fig, "05_features.png", [
        "Every 50 ms, the last 200 ms of each channel is summarised by features: "
        "RMS, MAV, waveform length, zero crossings, slope changes, log-variance, mean/median frequency.",
        f"{X.shape[0]} windows here. The classifier sees one row of features per window.",
        "Log-variance is RMS on a log scale. It treats light and strong efforts alike, "
        "so the classifier learns the pattern rather than the effort level."])

    # ---- 6. classifier
    X, t_end, _ = F.feature_matrix(emg, fs)
    idx = np.minimum((t_end * fs).astype(int) - 1, sess.n - 1)
    y = lab_vec[idx]
    reps = sorted({lab.get("rep", 0) for lab in sess.labels})
    test_rep = reps[-1]
    t_split = min(lab["start"] for lab in sess.labels if lab.get("rep", 0) == test_rep) - 1
    test_lab = [lab for lab in sess.labels if lab.get("rep", 0) == test_rep]
    in_test = np.zeros(len(t_end), bool)
    for lab in test_lab:
        in_test |= (t_end > lab["start"] - 1.5) & (t_end < lab["end"] + 2.5)
    train = ~in_test & (t_end > 2) & (rest[idx] | (y != REST))
    mu, sd = X[train].mean(axis=0), X[train].std(axis=0) + 1e-9
    model = _lda_fit((X[train] - mu) / sd, y[train])
    pred = _lda_predict(model, (X - mu) / sd)
    classes = [REST] + gestures
    tsel = in_test
    fig, ax = plt.subplots(figsize=(13, 3.6))
    ax.scatter(t_end[tsel], [classes.index(v) + 0.12 for v in y[tsel]], s=6, color="k", label="true (cue)")
    ax.scatter(t_end[tsel], [classes.index(v) - 0.12 for v in pred[tsel]], s=6, color="tab:red",
               label="predicted")
    ax.set_yticks(range(len(classes)), classes)
    ax.set_xlabel("s"); ax.legend(loc="upper right")
    ax.set_title(f"6. LDA classifier on unseen repetition {test_rep}" + tag)
    acc = np.mean(pred[tsel] == y[tsel])
    save(fig, "06_classifier.png", [
        "Linear discriminant analysis: each class is a cloud in feature space with a shared shape; "
        "a window goes to the nearest cloud. Fast, few parameters, a standard EMG baseline.",
        f"Trained on the other repetitions, tested on repetition {test_rep}: {acc:.0%} of windows right.",
        "Most errors sit at the edges of a gesture. The cue says 'brow' 0.3 s before the muscle "
        "moves, and the window still overlaps the end of a gesture after it stops."])

    # ---- 7. pedal (prototype)
    best = {g: int(np.argmax(env[lab_vec == g].mean(axis=0))) for g in gestures}
    rest_lv = env[rest].mean(axis=0) + 3 * env[rest].std(axis=0)
    full_lv = np.array([np.percentile(env[lab_vec != REST][:, k], 95) for k in range(nch)])
    mapper = GatedMapper(gestures, best, rest_lv, full_lv)
    vals, act = [], []
    for i, ti in enumerate(t_end):
        a_, v = mapper.step(pred[i], env[idx[i]])
        vals.append(v); act.append(a_)
    vals = np.array(vals)
    fig, axes = plt.subplots(2, 1, sharex=True, figsize=(13, 6))
    for k in range(nch):
        axes[0].plot(t[win][::20], env[win, k][::20], lw=1, label=f"CH{k + 1}")
    axes[0].set_ylabel("envelope µV"); axes[0].legend(fontsize=8)
    shade(axes[0], w0, w1)
    wsel = (t_end > w0) & (t_end < w1)
    for i, g in enumerate(gestures):
        axes[1].plot(t_end[wsel], vals[wsel, i], lw=1.6, color=COL.get(g), label=f"param driven by {g}")
    axes[1].set(ylabel="pedal value 0-1", xlabel="s", ylim=(-0.05, 1.05))
    axes[1].legend(fontsize=8)
    shade(axes[1], w0, w1)
    axes[0].set_title("7. PROTOTYPE: gesture picks the parameter, envelope sets its value" + tag)
    save(fig, "07_pedal.png", [
        "PROTOTYPE, offline only. Not tuned, and the gesture-to-effect mapping is not decided.",
        "The classifier decides which gesture is in control (it must win 3 windows in a row, 150 ms).",
        "That gesture's parameter follows its envelope on its best channel, scaled 0-1 from rest to "
        "full effort, with a fast attack (80 ms) and slow release (400 ms).",
        "e.g. brow -> wah/filter sweep, frown -> drive, jaw -> a third control. A real pedal would "
        "receive these values over the link and map them to effect parameters."])
    print(f"\nwrote {out}/")


if __name__ == "__main__":
    main()
