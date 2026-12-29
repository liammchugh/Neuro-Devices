#!/usr/bin/env python3
"""Evaluate a recorded session and write a report.

    python tools/evaluate_session.py data/2026-12-30_forehead            # <stem>.npz + .json
    python tools/evaluate_session.py data/x --out reports/x --mains 50
    python tools/evaluate_session.py --synthetic --out reports/synthetic  # SYNTHETIC test data

Writes report.md, report.json and PNG figures into --out (default: reports/<stem>).
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from emgproc import load  # noqa: E402
from emgproc.evaluate import evaluate  # noqa: E402
from emgproc.report import write  # noqa: E402
from emgproc.synthetic import make_session  # noqa: E402


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("session", nargs="?", help="session stem (or a revA_host.py CSV)")
    ap.add_argument("--synthetic", action="store_true", help="generate SYNTHETIC data instead")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--mains", type=float)
    ap.add_argument("--out")
    a = ap.parse_args()

    if a.synthetic:
        sess = make_session(seed=a.seed)
        name = f"synthetic_seed{a.seed}"
        title = f"EMG processing report: SYNTHETIC session (seed {a.seed})"
    elif a.session:
        sess = load(a.session)
        name = Path(a.session).with_suffix("").name
        title = f"EMG processing report: {name}"
    else:
        ap.error("give a session stem or --synthetic")
    if not sess.labels:
        print("note: no labels in this session; only the quality section is meaningful")
    rep, arrays = evaluate(sess, mains=a.mains)
    path = write(rep, sess, arrays, a.out or Path("reports") / name, title)
    print(path.read_text())
    print(f"\nwrote {path.parent}/")


if __name__ == "__main__":
    main()
