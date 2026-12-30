"""Session files: raw EMG plus gesture labels.

A session is two files with the same stem:

    <stem>.npz   uv: float32 (n_samples, n_channels) in µV, loffP/loffN: uint8 (n_samples,)
    <stem>.json  metadata and labels:
        {"fs": 4000, "channels": ["ch1", ...], "synthetic": false,
         "labels": [{"start": 3.0, "end": 5.0, "gesture": "brow", "level": "medium"}, ...],
         ...free-form metadata (board, gain, placement, mains, notes)}

Times are seconds from the first sample. Anything not inside a label is rest.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

REST = "rest"


@dataclass
class Session:
    uv: np.ndarray                      # (n, ch) µV
    fs: float
    labels: list[dict] = field(default_factory=list)
    meta: dict = field(default_factory=dict)
    loff: np.ndarray | None = None      # (n, 2) loffP, loffN bit masks

    @property
    def n(self) -> int:
        return self.uv.shape[0]

    @property
    def nch(self) -> int:
        return self.uv.shape[1]

    @property
    def synthetic(self) -> bool:
        return bool(self.meta.get("synthetic", False))

    def gestures(self) -> list[str]:
        return sorted({lab["gesture"] for lab in self.labels})

    def label_vector(self) -> np.ndarray:
        """Per-sample gesture name ('rest' outside labels)."""
        out = np.full(self.n, REST, dtype=object)
        for lab in self.labels:
            a, b = int(lab["start"] * self.fs), int(lab["end"] * self.fs)
            out[max(a, 0):min(b, self.n)] = lab["gesture"]
        return out

    def save(self, stem: str | Path) -> None:
        stem = Path(stem)
        stem.parent.mkdir(parents=True, exist_ok=True)
        arrays: dict[str, np.ndarray] = {"uv": self.uv.astype(np.float32)}
        if self.loff is not None:
            arrays["loffP"] = self.loff[:, 0].astype(np.uint8)
            arrays["loffN"] = self.loff[:, 1].astype(np.uint8)
        np.savez_compressed(stem.with_suffix(".npz"), **arrays)
        meta = dict(self.meta, fs=self.fs, labels=self.labels,
                    channels=[f"ch{k + 1}" for k in range(self.nch)])
        stem.with_suffix(".json").write_text(json.dumps(meta, indent=1))


def load(stem: str | Path) -> Session:
    """Load <stem>.npz + <stem>.json, or a revA_host.py CSV (no labels)."""
    stem = Path(stem)
    if stem.suffix == ".csv":
        raw = np.genfromtxt(stem, delimiter=",", names=True)
        chans = [c for c in (raw.dtype.names or ()) if c.startswith("ch")]
        uv = np.column_stack([raw[c] for c in chans])
        loff = np.column_stack([raw["loffP"], raw["loffN"]]).astype(np.uint8)
        return Session(uv=uv, fs=4000.0, meta={"source": str(stem), "fs_assumed": True}, loff=loff)
    stem = stem.with_suffix("")
    meta = json.loads(stem.with_suffix(".json").read_text())
    with np.load(stem.with_suffix(".npz")) as z:
        uv = z["uv"].astype(np.float64)
        loff = np.column_stack([z["loffP"], z["loffN"]]) if "loffP" in z else None
    labels = meta.pop("labels", [])
    fs = float(meta.pop("fs"))
    return Session(uv=uv, fs=fs, labels=labels, meta=meta, loff=loff)
