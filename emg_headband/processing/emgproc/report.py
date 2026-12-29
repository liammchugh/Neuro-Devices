"""Write an evaluation report: Markdown summary plus PNG figures."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .evaluate import Report
from .session import Session


def _table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def _fmt(v, nd=1):
    return "–" if v is None else (f"{v:.{nd}f}" if isinstance(v, float) else str(v))


def markdown(rep: Report, sess: Session, title: str) -> str:
    chs = [f"CH{k + 1}" for k in range(sess.nch)]
    s = [f"# {title}", ""]
    if rep.synthetic:
        s += ["> **SYNTHETIC DATA, NOT A RECORDING.** These numbers only show that the "
              "pipeline runs. They say nothing about the board or about real muscles.", ""]
    s += [f"{rep.duration_s:.0f} s at {rep.fs:.0f} Hz, {sess.nch} channels, "
          f"{len(sess.labels)} labelled trials. Placement: {sess.meta.get('placement', 'not recorded')}.", ""]

    q = rep.quality
    s += ["## 1. Signal quality (rest)", "",
          _table(["", *chs], [
              ["rest noise, 20–450 Hz (µVrms)", *q["rest_rms_uv"]],
              ["mains line before filtering (µV peak)", *q["mains_line_uv_peak"]],
              ["DC offset (mV)", *q["dc_offset_mv"]],
              ["time near clipping", *[f"{v:.2%}" for v in q["near_clip_fraction"]]],
          ]), "",
          f"Lead-off flagged {_fmt(q['leadoff_fraction'] and q['leadoff_fraction'] * 100)} % of the time "
          "(only meaningful with `leadoff on`).", ""]

    s += ["## 2. Activation above rest (dB) and crosstalk", "",
          "Each row: one gesture, its mean EMG-band RMS on each channel over rest. "
          "Crosstalk is the same row scaled so the strongest channel is 1.", "",
          _table(["gesture", *[f"{c} dB" for c in chs], *[f"{c} xtalk" for c in chs]],
                 [[g, *rep.activation_db[g], *rep.crosstalk[g]] for g in rep.activation_db]), ""]

    s += ["## 3. Envelopes (continuous control)", "",
          "Delay is measured from the true muscle onset (zero-phase reference), so it is "
          "processing delay only. Ripple is std/mean of the envelope (lower is steadier). "
          "Level order is the rank correlation of hold level with light/medium/strong "
          "(1.0 = always in order).", "",
          _table(["method", "delay median (ms)", "delay p90 (ms)", "detected", "rest ripple",
                  "hold ripple", "level order", "active/rest (dB)"],
                 [[e["method"], _fmt(e["onset_delay_ms_median"], 0), _fmt(e["onset_delay_ms_p90"], 0),
                   e["detected"], _fmt(e["rest_ripple_cv"], 2), _fmt(e["hold_ripple_cv"], 2),
                   _fmt(e["level_order_rho"], 2), _fmt(e["active_vs_rest_db"], 1)]
                  for e in rep.envelopes]), ""]

    s += ["## 4. Gesture classification (discrete control)", "",
          "Shrinkage LDA on 200 ms windows every 50 ms, rest included as a class, "
          "trained on all but one repetition and tested on the one left out.", ""]
    if rep.classification:
        s += [_table(["features", "accuracy", "balanced accuracy", "windows"],
                     [[k, f"{v['accuracy']:.1%}", f"{v['balanced_accuracy']:.1%}", v["windows"]]
                      for k, v in rep.classification.items()]), ""]
        best = max(rep.classification.items(), key=lambda kv: kv[1]["balanced_accuracy"])
        s += [f"Confusion for **{best[0]}** (rows true, columns predicted):", "",
              _table(["", *best[1]["classes"]],
                     [[c, *row] for c, row in zip(best[1]["classes"], best[1]["confusion"])]), ""]
    else:
        s += ["Needs at least two repetitions and two classes.", ""]
    s += ["Figures: `overview.png`, `envelopes.png`, `activation.png`.", ""]
    return "\n".join(s)


def figures(rep: Report, sess: Session, arrays: dict, out: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    tag = "  [SYNTHETIC]" if rep.synthetic else ""
    t = np.arange(sess.n) / sess.fs
    emg = arrays["emg"]
    colors = {"brow": "tab:blue", "frown": "tab:orange", "jaw": "tab:green"}

    def shade(ax):
        for lab in sess.labels:
            ax.axvspan(lab["start"], lab["end"], color=colors.get(lab["gesture"], "gray"), alpha=0.12, lw=0)

    dec = max(int(sess.fs // 500), 1)
    fig, axes = plt.subplots(sess.nch, 1, sharex=True, figsize=(14, 2.2 * sess.nch + 0.6))
    for k, ax in enumerate(np.atleast_1d(axes)):
        ax.plot(t[::dec], emg[::dec, k], lw=0.4, color="k")
        shade(ax)
        ax.set_ylabel(f"CH{k + 1} µV")
        lim = np.percentile(np.abs(emg[int(2 * sess.fs):, k]), 99.9) * 1.2
        ax.set_ylim(-lim, lim)
    np.atleast_1d(axes)[0].set_title("20–450 Hz EMG; shading = cue (blue brow, orange frown, green jaw)" + tag)
    np.atleast_1d(axes)[-1].set_xlabel("s")
    fig.tight_layout(); fig.savefig(out / "overview.png", dpi=110); plt.close(fig)

    envs = arrays["envelopes"]
    fig, axes = plt.subplots(sess.nch, 1, sharex=True, figsize=(14, 2.2 * sess.nch + 0.6))
    for k, ax in enumerate(np.atleast_1d(axes)):
        for name, e in envs.items():
            ax.plot(t[::dec], e[::dec, k], lw=0.8, label=name)
        shade(ax)
        ax.set_ylabel(f"CH{k + 1}")
    np.atleast_1d(axes)[0].legend(fontsize=7, ncol=len(envs), loc="upper right")
    np.atleast_1d(axes)[0].set_title("Causal envelopes" + tag)
    np.atleast_1d(axes)[-1].set_xlabel("s")
    fig.tight_layout(); fig.savefig(out / "envelopes.png", dpi=110); plt.close(fig)

    gs = list(rep.activation_db)
    if gs:
        m = np.array([rep.activation_db[g] for g in gs])
        fig, ax = plt.subplots(figsize=(1.6 * sess.nch + 2, 0.7 * len(gs) + 1.5))
        im = ax.imshow(m, cmap="viridis", aspect="auto")
        ax.set_xticks(range(sess.nch), [f"CH{k + 1}" for k in range(sess.nch)])
        ax.set_yticks(range(len(gs)), gs)
        for i in range(len(gs)):
            for j in range(sess.nch):
                ax.text(j, i, f"{m[i, j]:.0f}", ha="center", va="center", color="w")
        fig.colorbar(im, label="dB over rest")
        ax.set_title("Activation" + tag)
        fig.tight_layout(); fig.savefig(out / "activation.png", dpi=110); plt.close(fig)


def write(rep: Report, sess: Session, arrays: dict, out: str | Path, title: str) -> Path:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "report.md").write_text(markdown(rep, sess, title))
    (out / "report.json").write_text(json.dumps(rep.__dict__, indent=1, default=float))
    figures(rep, sess, arrays, out)
    return out / "report.md"
