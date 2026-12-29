#!/usr/bin/env python3
"""Record a labelled gesture session from the Rev A board (raw 4 kSPS, all channels).

    python tools/record_gestures.py --name forehead --placement "flex: CH1 R frontalis, CH2 corrugator, CH3 L temporalis, REF midline"
    python tools/record_gestures.py --name forearm --gestures fist --reps 5
    python tools/record_gestures.py --check          # 10 s of rest: noise and lead-off, no file
    python tools/record_gestures.py --sim --name test --start   # SYNTHETIC board, no hardware

With --sim a simulated wearer follows the cues (0.3 s reaction time), so the
whole record -> evaluate path can be tried without electrodes. Those files
are named SIM_..., and marked "synthetic": true.

The terminal shows each cue (gesture and effort level) for 2 s, then REST.
Keep your face relaxed between cues and look at the screen.
Writes data/<date>_<name>.npz and .json, ready for tools/evaluate_session.py.

SAFETY: with electrodes on, the laptop must run on its battery with the charger
unplugged, and no guitar, amp or pedal may be connected to anything.
"""
import argparse
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from emgproc.filters import Preprocess, run  # noqa: E402
from emgproc.protocol import GESTURES, LEVELS, make_protocol, protocol_length  # noqa: E402
from emgproc.session import Session  # noqa: E402
from emgproc.simsource import SimStream  # noqa: E402
from emgproc.stream import Stream  # noqa: E402

CUE_TEXT = dict(GESTURES, fist="Make a fist", wrist="Bend your wrist up")


_last = None


def banner(text, sub=""):
    global _last
    if (text, sub) == _last:
        return
    _last = (text, sub)
    sys.stdout.write("\x1b[2J\x1b[H\n\n")
    sys.stdout.write(f"    \x1b[1m{text}\x1b[0m\n\n    {sub}\n")
    sys.stdout.flush()


def check(st: Stream, seconds: float = 10.0):
    print(f"Recording {seconds:.0f} s of rest. Stay still and relaxed.")
    time.sleep(seconds + 0.5)
    uv, loff = st.read()
    emg = run(Preprocess(st.fs, st.nch), uv)[int(2 * st.fs):]
    for k in range(st.nch):
        p = bool((loff[:, 0] >> k & 1).any())
        n = bool((loff[:, 1] >> k & 1).any())
        print(f"CH{k + 1}: rest {emg[:, k].std():6.2f} µVrms (20-450 Hz)   lead-off P={'OFF' if p else 'ok'}"
              f" N={'OFF' if n else 'ok'}")
    print("Good contact: a few µVrms or less and no OFF flags. Over ~10 µVrms: re-prep the skin "
          "or press the electrodes on.")


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--port")
    ap.add_argument("--name", default="session")
    ap.add_argument("--placement", default="", help="where each electrode was, for the record")
    ap.add_argument("--gestures", nargs="+", default=list(GESTURES))
    ap.add_argument("--levels", nargs="+", default=LEVELS)
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--hold", type=float, default=2.0)
    ap.add_argument("--rest", type=float, default=3.0)
    ap.add_argument("--mains", type=int, default=60, choices=[50, 60])
    ap.add_argument("--leadoff", action="store_true", help="record lead-off flags (adds 6 nA DC)")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--yes", action="store_true", help="skip the safety question")
    ap.add_argument("--out", default="data")
    ap.add_argument("--sim", action="store_true", help="SYNTHETIC board: no hardware, wearer follows cues")
    ap.add_argument("--start", action="store_true", help="don't wait for Enter")
    a = ap.parse_args()

    if not a.yes and not a.sim:
        ans = input("Electrodes on skin? Laptop on battery, charger unplugged, no guitar gear "
                    "connected? [y/N] ")
        if ans.strip().lower() != "y":
            sys.exit("Unplug the charger and any instrument gear first.")

    setup = ["ch 3", f"mains {a.mains}", "rld on", "leadoff on" if (a.leadoff or a.check) else "leadoff off"]
    st = SimStream(mains=a.mains) if a.sim else Stream(a.port, setup)
    sim = st.set_intent if a.sim else (lambda *args, **kw: None)
    chunks, actual = [], []
    try:
        if a.check:
            check(st)
            return
        labels = make_protocol(a.gestures, a.levels, a.reps, a.hold, a.rest, seed=int(time.time()))
        total = protocol_length(labels)
        print(f"{st.ser.port}: {st.fs:.0f} Hz, {st.nch} ch. {len(labels)} cues, {total / 60:.1f} min.")
        if not a.start:
            input("Press Enter to start. ")
        st.read()                               # drop anything before t=0
        t0_samples = st.samples
        cues = iter(labels + [None])
        cue = next(cues)
        showing = None
        while True:
            uv, loff = st.read()
            if len(uv):
                chunks.append((uv, loff))
            t = (st.samples - t0_samples) / st.fs   # board time, not wall time
            if t >= total:
                break
            if cue is not None and t >= cue["start"] and showing is None:
                lvl = cue["level"]
                banner(f"{CUE_TEXT.get(cue['gesture'], cue['gesture']).upper()}  ({lvl})",
                       f"{len(actual) + 1}/{len(labels)}")
                showing = dict(cue, start=round(t, 4))
                sim(cue["gesture"], lvl)
            elif showing is not None and t >= cue["end"]:
                actual.append(dict(showing, end=round(t, 4)))
                sim(None)
                banner("rest", f"next in ~{a.rest:.0f} s   |   {len(actual)}/{len(labels)} done")
                showing = None
                cue = next(cues)
            elif showing is None and cue is None:
                banner("rest", f"finishing... {total - t:.0f} s")  # redraws once a second
            time.sleep(0.01)
        banner("done")
    except KeyboardInterrupt:
        print("\nstopped early; saving what was recorded")
    finally:
        missing, bad = st.missing, st.bad
        st.close()

    if a.check or not chunks:
        return
    uv = np.vstack([c[0] for c in chunks])
    loff = np.vstack([c[1] for c in chunks])
    meta = {"synthetic": bool(a.sim), "board": "SYNTHETIC (simsource)" if a.sim else "Rev A", "header": st.header, "mains": a.mains,
            "placement": a.placement, "leadoff": a.leadoff, "missing_samples": missing,
            "bad_frames": bad, "recorded": datetime.now().isoformat(timespec="seconds"),
            "hold_s": a.hold, "rest_s": a.rest}
    if a.sim:
        meta["placement"] = "synthetic: ch1 frontalis, ch2 corrugator, ch3 temporalis"
        meta["note"] = "SYNTHETIC DATA, NOT A RECORDING"
    prefix = "SIM_" if a.sim else ""
    stem = Path(a.out) / f"{prefix}{datetime.now():%Y-%m-%d_%H%M}_{a.name}"
    Session(uv=uv, fs=st.fs, labels=actual, meta=meta, loff=loff).save(stem)
    print(f"saved {stem}.npz/.json: {len(uv) / st.fs:.0f} s, {len(actual)} cues, "
          f"missing samples {missing}, bad frames {bad}")
    print(f"next: python tools/evaluate_session.py {stem}")


if __name__ == "__main__":
    main()
