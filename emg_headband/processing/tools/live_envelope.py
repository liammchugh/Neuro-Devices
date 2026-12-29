#!/usr/bin/env python3
"""Live envelopes on the Mac from the raw 4 kSPS stream, as a pedal would compute them.

    python tools/live_envelope.py                      # rect+LP 5 Hz
    python tools/live_envelope.py --method rms --win 0.1
    python tools/live_envelope.py --method tkeo

Top: 20-450 Hz EMG per channel. Bottom: the causal envelope, plus a 0-1
"pedal" value per channel scaled between the rest level (calibrated in the
first 3 s, so stay relaxed) and --full µV. Close the window to stop.

SAFETY: with electrodes on, laptop on battery with the charger unplugged, no guitar gear.
"""
import argparse
import sys
import time
from collections import deque
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from emgproc import filters as flt  # noqa: E402
from emgproc.stream import Stream  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port")
    ap.add_argument("--method", default="rect", choices=["rect", "rms", "tkeo"])
    ap.add_argument("--fc", type=float, default=5.0, help="envelope low-pass (rect, tkeo)")
    ap.add_argument("--win", type=float, default=0.1, help="RMS window, s")
    ap.add_argument("--full", type=float, default=200.0, help="envelope µV that maps to pedal 1.0")
    ap.add_argument("--mains", type=int, default=60)
    ap.add_argument("--window", type=float, default=6.0)
    a = ap.parse_args()

    import matplotlib.pyplot as plt

    st = Stream(a.port, ["ch 3", f"mains {a.mains}", "rld on", "leadoff off"])
    fs, nch = st.fs, st.nch
    pre = flt.Preprocess(fs, nch, a.mains)
    env = {"rect": lambda: flt.RectLP(fs, nch, a.fc), "rms": lambda: flt.MovingRMS(fs, nch, a.win),
           "tkeo": lambda: flt.TKEO(fs, nch, a.fc)}[a.method]()
    dec = 16                                        # 250 Hz for drawing
    n = int(a.window * fs / dec)
    raw_buf = [deque([np.nan] * n, maxlen=n) for _ in range(nch)]
    env_buf = [deque([np.nan] * n, maxlen=n) for _ in range(nch)]
    rest_level, calib, t_start = None, [], time.time()

    fig, axes = plt.subplots(2, 1, sharex=True, figsize=(11, 7))
    t = np.arange(-n, 0) * dec / fs
    lr = [axes[0].plot(t, list(b), lw=0.6, label=f"CH{k + 1}")[0] for k, b in enumerate(raw_buf)]
    le = [axes[1].plot(t, list(b), lw=1.2, label=f"CH{k + 1}")[0] for k, b in enumerate(env_buf)]
    axes[0].set_ylabel("EMG 20-450 Hz (µV)")
    axes[1].set_ylabel(f"{env.name} (µV)")
    axes[1].set_xlabel("s")
    axes[0].legend(loc="upper left", fontsize=8)
    txt = axes[1].text(0.01, 0.95, "", transform=axes[1].transAxes, va="top", family="monospace",
                       fontsize=9, bbox=dict(fc="white", alpha=0.8, lw=0))
    for ax in axes:
        ax.grid(alpha=0.3)
    axes[-1].set_xlim(t[0], 0)
    fig.suptitle(f"Rev A live processing ({st.ser.port}, causal, {fs:.0f} Hz)")
    fig.tight_layout()
    plt.ion(); plt.show()
    try:
        while plt.fignum_exists(fig.number):
            uv, _ = st.read()
            if len(uv):
                e = pre.process(uv)
                v = env.process(e)
                for k in range(nch):
                    raw_buf[k].extend(e[::dec, k]); env_buf[k].extend(v[::dec, k])
                if rest_level is None:
                    calib.append(v)
                    if time.time() - t_start > 3.0:
                        c = np.vstack(calib)[int(fs):]       # skip filter start-up
                        rest_level = c.mean(axis=0) + 3 * c.std(axis=0)
                for k in range(nch):
                    lr[k].set_ydata(list(raw_buf[k])); le[k].set_ydata(list(env_buf[k]))
                for ax in axes:
                    ax.relim(); ax.autoscale_view(scalex=False)
                last = np.array([env_buf[k][-1] for k in range(nch)])
                if rest_level is None:
                    txt.set_text("calibrating rest... stay relaxed")
                else:
                    pedal = np.clip((last - rest_level) / (a.full - rest_level), 0, 1)
                    txt.set_text("\n".join(f"CH{k + 1} {last[k]:7.1f} µV  pedal {pedal[k]:4.2f} "
                                           + "#" * int(pedal[k] * 20) for k in range(nch))
                                 + f"\nmissing samples {st.missing}")
            fig.canvas.draw_idle()
            plt.pause(0.04)
    except KeyboardInterrupt:
        pass
    finally:
        st.close()


if __name__ == "__main__":
    main()
