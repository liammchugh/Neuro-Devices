#!/usr/bin/env python3
"""Live plot of the Rev A bring-up firmware's plot stream.

Sends `plot <mode>` to the board and draws the last few seconds of each channel
in µV. Close the window (or Ctrl-C) to stop; the board is sent `stop`.

    python tools/revA_live.py                 # auto-finds /dev/cu.usbmodem*
    python tools/revA_live.py --mode env      # wide | emg | env
    python tools/revA_live.py --snapshot out.png --seconds 6   # save one frame, no window

Needs: pip install pyserial numpy matplotlib
"""
import argparse, glob, re, sys, time
from collections import deque

import numpy as np
import serial

FS = 250  # the firmware's plot rate
PAIR = re.compile(rb"(\w+):(-?[\d.]+)")
TITLES = {
    "wide": "wide: 0.5 Hz HPF, mains notch, 100 Hz LPF (blinks/EOG + EMG)",
    "emg": "emg: 20-450 Hz band, mains notches",
    "env": "env: rectified EMG, 5 Hz LPF (activation envelope)",
}


def find_port():
    ports = sorted(glob.glob("/dev/cu.usbmodem*"))
    if not ports:
        sys.exit("No /dev/cu.usbmodem* port. Is the board plugged in, and is the monitor closed?")
    return ports[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port")
    ap.add_argument("--mode", default="emg", choices=["wide", "emg", "env"])
    ap.add_argument("--window", type=float, default=5.0, help="seconds shown")
    ap.add_argument("--snapshot", help="save a PNG after --seconds and exit (no window)")
    ap.add_argument("--seconds", type=float, default=6.0)
    a = ap.parse_args()

    if a.snapshot:
        import matplotlib
        matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    s = serial.Serial()
    s.port = a.port or find_port(); s.baudrate = 115200; s.timeout = 0.05
    s.dtr = False; s.rts = False  # don't reset the board on open
    s.open()
    s.write(b"stop\r\n"); time.sleep(0.3); s.reset_input_buffer()
    s.write(f"plot {a.mode}\r\n".encode())

    n = int(a.window * FS)
    bufs = {}
    pending = b""

    def pump():
        nonlocal pending
        pending += s.read(8192)
        *lines, pending = pending.split(b"\n")
        for ln in lines:
            pairs = PAIR.findall(ln)
            if not pairs or not pairs[0][0].startswith(b"ch"):
                continue
            for k, v in pairs:
                bufs.setdefault(k.decode(), deque([np.nan] * n, maxlen=n)).append(float(v))

    t_end = time.time() + 1.5
    while not bufs and time.time() < t_end:
        pump()
    if not bufs:
        s.write(b"stop\r\n"); s.close()
        sys.exit("No plot data from the board. Is another program holding the port?")
    chans = [k for k in bufs if k.startswith("ch")]
    flags = [k for k in bufs if k.startswith("loff")]

    fig, axes = plt.subplots(len(chans), 1, sharex=True, figsize=(11, 2.3 * len(chans) + 0.8))
    axes = np.atleast_1d(axes)
    t = np.arange(-n, 0) / FS
    lines = []
    for ax, k in zip(axes, chans):
        (l,) = ax.plot(t, list(bufs[k]), lw=0.8)
        ax.set_ylabel(k.replace("_uV", "") + " (µV)")
        ax.grid(alpha=0.3)
        lines.append(l)
    info = axes[0].text(0.01, 0.95, "", transform=axes[0].transAxes, va="top", fontsize=8,
                        family="monospace", bbox=dict(fc="white", alpha=0.7, lw=0))
    axes[-1].set_xlabel("seconds")
    axes[-1].set_xlim(t[0], 0)
    fig.suptitle(f"Rev A live, {s.port}  |  {TITLES[a.mode]}", fontsize=10)
    fig.tight_layout()

    def refresh():
        txt = []
        for ax, k, l in zip(axes, chans, lines):
            y = np.array(bufs[k]); l.set_ydata(y)
            ok = y[~np.isnan(y)]
            if ok.size:
                lo, hi = np.percentile(ok, [0.5, 99.5]); pad = max((hi - lo) * 0.15, 1.0)
                ax.set_ylim(lo - pad, hi + pad)
                rms = np.sqrt(np.mean((ok - ok.mean()) ** 2))
                txt.append(f"{k[:3]} rms {rms:7.2f} µV")
        if flags:
            txt.append(" ".join(f"{k}={int(bufs[k][-1])}" for k in flags))
        info.set_text("\n".join(txt))

    try:
        if a.snapshot:
            t_end = time.time() + a.seconds
            while time.time() < t_end:
                pump()
            refresh(); fig.savefig(a.snapshot, dpi=110)
            print("saved", a.snapshot)
        else:
            plt.ion(); plt.show()
            while plt.fignum_exists(fig.number):
                pump(); refresh()
                fig.canvas.draw_idle(); plt.pause(0.04)
    except KeyboardInterrupt:
        pass
    finally:
        s.write(b"stop\r\n"); s.close()


if __name__ == "__main__":
    main()
